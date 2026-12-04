"""The polite fetcher: robots.txt, per-host rate limits, size and redirect caps, and a disk cache.

Every request goes out with the same honest user agent. A URL that robots.txt
disallows is never requested; a host whose robots.txt cannot be read (a 5xx
after back-off, a timeout, a network error or too large) is treated as
disallowing every URL for the run. A page behind a paywall, login or bot check is
recorded with the reason and never requested again by the same ``Fetcher``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import http.client
import socket
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urljoin, urlsplit

from tracehound.config import DEFAULT_PROJECT_URL, CollectSettings

Outcome = Literal["ok", "robots", "http_error", "paywall", "login", "bot_check", "budget", "too_large",
                  "too_many_redirects", "timeout", "network", "offline_miss"]
Kind = Literal["page", "listing", "api", "robots"]

_ALLOWED_SCHEMES = ("http", "https")
_CAPTCHA_FORMS = ("g-recaptcha", "h-captcha", "cf-challenge", "cf-turnstile")
_CAPTCHA_ELEMENT = re.compile(r"""(id|class)\s*=\s*["'][^"']*captcha""")
_BLOCKING_OUTCOMES = ("paywall", "login", "bot_check")
_MAX_BACKOFF_SECONDS = 300.0
_MIN_INTERVAL_SECONDS = 1.0
ROBOTS_UNREACHABLE = "robots.txt unreachable"
_BUDGET_TEXT = re.compile(
    r"insufficient budget|budget\s+(?:has\s+been\s+|is\s+|was\s+)?(?:exhausted|exceeded|used up|depleted)|out of budget")


def user_agent() -> str:
    """The honest user agent: ``tracehound/<installed version> (+<project URL>)``."""
    try:
        installed = version("tracehound")
    except PackageNotFoundError:
        installed = "0"
    return f"tracehound/{installed} (+{DEFAULT_PROJECT_URL})"


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FetchResult:
    url: str
    final_url: str | None
    status: int | None
    content_type: str | None
    body: bytes | None
    from_cache: bool
    outcome: Outcome
    reason: str
    via_archive: bool = False

    @classmethod
    def missing(cls, url: str, outcome: Outcome, reason: str) -> FetchResult:
        return cls(url=url, final_url=None, status=None, content_type=None, body=None,
                   from_cache=False, outcome=outcome, reason=reason)


@dataclass(frozen=True)
class AccessMarkers:
    """Case-insensitive substrings that show a page is behind a paywall, a login or a bot check."""

    paywall: tuple[str, ...] = ()
    login: tuple[str, ...] = ()
    bot_check: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------


class Clock(Protocol):
    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


class TransportError(Exception):
    """The request could not be completed (connection, DNS, refused redirect target)."""


class TransportTimeout(TransportError):
    """The request timed out."""


class TooManyRedirects(TransportError):
    """The request was redirected more times than allowed."""


@dataclass(frozen=True)
class TransportResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes
    final_url: str
    truncated: bool
    redirects: int


class Transport(Protocol):
    def get(self, url: str, *, headers: Mapping[str, str], max_bytes: int, max_redirects: int,
            timeout: float) -> TransportResponse: ...


class _CountingRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, max_redirects: int) -> None:
        super().__init__()
        self.max_redirects = max_redirects
        self.redirects = 0
        self.max_redirections = max_redirects + 1  # our own count is the one that trips

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        target = urljoin(req.full_url, newurl)
        if urlsplit(target).scheme.lower() not in _ALLOWED_SCHEMES:
            raise TransportError(f"redirect to a non-http(s) target refused: {target}")
        self.redirects += 1
        if self.redirects > self.max_redirects:
            raise TooManyRedirects(f"more than {self.max_redirects} redirects")
        new = super().redirect_request(req, fp, code, msg, headers, target)
        old, moved = urlsplit(req.full_url), urlsplit(target)
        if new is not None and (old.scheme, old.hostname, old.port) != (moved.scheme, moved.hostname, moved.port):
            # A credential sent to an API host never follows a redirect to another host.
            for name in list(new.headers):
                if name.lower() in ("authorization", "x-api-key"):
                    del new.headers[name]
        return new


def _read_capped(stream, max_bytes: int) -> tuple[bytes, bool]:  # noqa: ANN001
    data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        return data[:max_bytes], True
    return data, False


class UrllibTransport:
    """HTTP(S) GET through ``urllib.request`` with a redirect cap and a size cap."""

    def get(self, url: str, *, headers: Mapping[str, str], max_bytes: int, max_redirects: int,
            timeout: float) -> TransportResponse:
        if urlsplit(url).scheme.lower() not in _ALLOWED_SCHEMES:
            raise TransportError(f"scheme not allowed: {url}")
        handler = _CountingRedirectHandler(max_redirects)
        opener = urllib.request.build_opener(handler)
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with opener.open(request, timeout=timeout) as response:
                body, truncated = _read_capped(response, max_bytes)
                return TransportResponse(status=response.status, headers=_lower_headers(response.headers),
                                         body=body, final_url=response.geturl(), truncated=truncated,
                                         redirects=handler.redirects)
        except urllib.error.HTTPError as exc:
            try:
                body, truncated = _read_capped(exc, max_bytes)
            except (OSError, socket.timeout, http.client.HTTPException):
                body, truncated = b"", False
            finally:
                exc.close()
            return TransportResponse(status=exc.code, headers=_lower_headers(exc.headers or {}), body=body,
                                     final_url=exc.geturl() or url, truncated=truncated,
                                     redirects=handler.redirects)
        except TransportError:
            raise
        except (socket.timeout, TimeoutError) as exc:
            raise TransportTimeout(str(exc) or "timed out") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise TransportTimeout(str(exc.reason) or "timed out") from None
            raise TransportError(str(exc.reason)) from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # A connection cut mid-body (IncompleteRead) or a malformed response is a failed read, not a crash.
            raise TransportError(f"{type(exc).__name__}: {exc}") from None


def _lower_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {str(k).lower(): str(v) for k, v in headers.items()}


def _header(headers: Mapping[str, str], name: str) -> str | None:
    name = name.lower()
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return None


# ---------------------------------------------------------------------------
# Fetcher
# ---------------------------------------------------------------------------


class _HostLimiter:
    """Thread-safe: the next request to a host starts no earlier than the previous start plus the interval."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._last_start: dict[str, float] = {}

    def wait(self, host: str, interval: float) -> None:
        with self._lock:
            now = self._clock.now()
            previous = self._last_start.get(host)
            start = now if previous is None else max(now, previous + interval)
            self._last_start[host] = start
        delay = start - now
        if delay > 0:
            self._clock.sleep(delay)


class Fetcher:
    """Fetches URLs politely and caches every result except offline misses and budget answers.

    Every request carries ``user_agent()``; the user agent cannot be changed.
    ``archive_budgets`` holds the archive fallback's budgets for the current
    collect run.
    """

    def __init__(self, settings: CollectSettings, cache_dir: Path, generation: int, *,
                 offline: bool = False, clock: Clock | None = None, transport: Transport | None = None) -> None:
        self.settings = settings
        self.cache_dir = Path(cache_dir)
        self.user_agent = user_agent()
        self.generation = generation
        self.archive_budgets: object | None = None
        self.offline = offline
        self.clock: Clock = clock if clock is not None else SystemClock()
        self.transport: Transport = transport if transport is not None else UrllibTransport()
        self.exhausted_hosts: set[str] = set()
        self._blocked: dict[str, FetchResult] = {}
        self._robots: dict[tuple[str, str], urllib.robotparser.RobotFileParser] = {}
        self._robots_unreachable: set[tuple[str, str]] = set()
        self._robots_locks: dict[tuple[str, str], threading.Lock] = {}
        self._lock = threading.Lock()
        self._limiter = _HostLimiter(self.clock)

    # -- public -------------------------------------------------------------

    def fetch(self, url: str, *, kind: Kind, host_interval: float | None = None,
              markers: AccessMarkers | None = None, authorization: str | None = None,
              api_terms: bool = False, api_key: str | None = None) -> FetchResult:
        """Fetch ``url``. ``authorization`` is an ``Authorization`` header value for an ``api`` request to a
        service the user holds a token for; it is sent only to that URL's host and never cached or logged.
        ``api_key`` is the same for services that take the user's key in an ``x-api-key`` header; it never
        changes whether robots.txt applies.
        ``api_terms`` is set only by an adapter whose source profile declares that its API is governed by the
        API's own terms (``[api] access_rule = "api_terms"``); then, and only for an ``api`` request carrying the
        user's token, robots.txt is not consulted. Every other request follows robots.txt."""
        with self._lock:
            recorded = self._blocked.get(url)
        if recorded is not None:
            return replace(recorded, from_cache=True)

        key = self._cache_key(url, kind)
        cached = self._read_cache(key)
        if cached is not None:
            self._remember_blocked(cached)
            return cached

        if self.offline:
            return FetchResult.missing(url, "offline_miss", "not in the cache and the run is offline")

        parts = urlsplit(url)
        if parts.scheme.lower() not in _ALLOWED_SCHEMES or not parts.hostname:
            return FetchResult.missing(url, "network", "scheme not allowed")
        host = parts.hostname.lower()

        with self._lock:
            exhausted = host in self.exhausted_hosts
        if exhausted:
            return FetchResult.missing(url, "budget", f"request budget for {host} is exhausted")

        crawl_delay = 0.0
        # robots.txt governs crawling. A token-authenticated request to a service's own API, made with a
        # token that service issued to the user, follows the API's terms and rate limits instead; every
        # other request follows robots.txt.
        if kind != "robots" and not (kind == "api" and authorization and api_terms):
            parser = self._robots_for(parts.scheme.lower(), parts.netloc.lower(), host_interval)
            if not parser.can_fetch(self.user_agent, url):
                with self._lock:
                    unreachable = (parts.scheme.lower(), parts.netloc.lower()) in self._robots_unreachable
                result = FetchResult.missing(url, "robots", ROBOTS_UNREACHABLE if unreachable
                                             else "disallowed by robots.txt")
                self._write_cache(key, result)
                return result
            crawl_delay = float(parser.crawl_delay(self.user_agent) or 0)

        interval = max(_MIN_INTERVAL_SECONDS,
                       host_interval if host_interval is not None else self.settings.default_min_interval_seconds,
                       crawl_delay)
        result = self._request(url, host, kind, interval, markers,
                               authorization if kind == "api" else None, api_key if kind == "api" else None)
        if result.outcome not in ("budget", "offline_miss"):
            self._write_cache(key, result)
        self._remember_blocked(result)
        return result

    def disallowed(self, url: str) -> bool:
        """True when robots.txt disallows ``url`` for tracehound. Never requests ``url`` itself."""
        parts = urlsplit(url)
        if parts.scheme.lower() not in _ALLOWED_SCHEMES or not parts.hostname:
            return False
        parser = self._robots_for(parts.scheme.lower(), parts.netloc.lower(), None)
        return not parser.can_fetch(self.user_agent, url)

    # -- robots -------------------------------------------------------------

    def _robots_for(self, scheme: str, netloc: str, host_interval: float | None) -> urllib.robotparser.RobotFileParser:
        site = (scheme, netloc)
        with self._lock:
            parser = self._robots.get(site)
            if parser is not None:
                return parser
            site_lock = self._robots_locks.setdefault(site, threading.Lock())
        with site_lock:
            with self._lock:
                parser = self._robots.get(site)
            if parser is not None:
                return parser
            result = self.fetch(f"{scheme}://{netloc}/robots.txt", kind="robots", host_interval=host_interval)
            parser = urllib.robotparser.RobotFileParser()
            unreachable = False
            if result.outcome == "ok" and result.body is not None:
                parser.parse(result.body.decode("utf-8", errors="ignore").splitlines())
            elif result.status in (401, 403):
                parser.disallow_all = True
            elif _robots_unreachable(result):
                parser.disallow_all = True
                unreachable = True
            else:  # 404, 410 and other answers: allow all
                parser.allow_all = True
            with self._lock:
                self._robots[site] = parser
                if unreachable:
                    self._robots_unreachable.add(site)
            return parser

    # -- request ------------------------------------------------------------

    def _request(self, url: str, host: str, kind: Kind, interval: float,
                 markers: AccessMarkers | None, authorization: str | None = None,
                 api_key: str | None = None) -> FetchResult:
        max_bytes = self.settings.max_listing_bytes if kind in ("listing", "api") else self.settings.max_response_bytes
        headers = {"User-Agent": self.user_agent}
        if authorization:
            headers["Authorization"] = authorization
        if api_key:
            headers["x-api-key"] = api_key
        attempt = 0
        while True:
            self._limiter.wait(host, interval)
            try:
                response = self.transport.get(url, headers=headers, max_bytes=max_bytes,
                                              max_redirects=self.settings.max_redirects,
                                              timeout=self.settings.timeout_seconds)
            except TooManyRedirects as exc:
                return FetchResult.missing(url, "too_many_redirects", str(exc) or "too many redirects")
            except TransportTimeout as exc:
                return FetchResult.missing(url, "timeout", str(exc) or "timed out")
            except TransportError as exc:
                return FetchResult.missing(url, "network", str(exc) or "network error")

            if self._is_budget_answer(response):
                with self._lock:
                    self.exhausted_hosts.add(host)
                return self._result(url, response, "budget", f"request budget for {host} is exhausted")

            if response.status in (429, 503):
                asked = self._retry_after(response)
                if asked is not None and asked > self.settings.max_wait_seconds:
                    # A long wait is the user's decision: stop this host and say how long the server asked for.
                    with self._lock:
                        self.exhausted_hosts.add(host)
                    return self._result(url, response, "budget",
                                        f"rate limited: {host} asks to wait {int(asked)} seconds, more than "
                                        f"collect.max_wait_seconds ({int(self.settings.max_wait_seconds)})")
                if attempt < self.settings.max_retries:
                    self.clock.sleep(min(asked if asked is not None else interval * 2 ** attempt,
                                         self.settings.max_wait_seconds, _MAX_BACKOFF_SECONDS))
                    attempt += 1
                    continue
                if response.status == 429:
                    with self._lock:
                        self.exhausted_hosts.add(host)
                    return self._result(url, response, "budget",
                                        f"rate limited: {host} still refused after {self.settings.max_retries} retries")
            return self._classify(url, response, markers)

    def _is_budget_answer(self, response: TransportResponse) -> bool:
        if response.status in (429, 403):
            text = response.body.decode("utf-8", errors="ignore").lower()
            if _BUDGET_TEXT.search(text):
                return True
        if response.status == 429:
            remaining = _header(response.headers, "X-RateLimit-Remaining")
            if remaining is not None and remaining.strip() == "0" and _header(response.headers, "Retry-After") is None:
                return True
        return False

    @staticmethod
    def _retry_after(response: TransportResponse) -> float | None:
        value = _header(response.headers, "Retry-After")
        if value is None:
            return None
        try:
            seconds = int(value.strip())
        except ValueError:
            return None
        return float(seconds) if seconds >= 0 else None

    def _classify(self, url: str, response: TransportResponse, markers: AccessMarkers | None) -> FetchResult:
        status = response.status
        if response.truncated:
            return self._result(url, response, "too_large", "response is larger than the size cap")
        if status == 401:
            return self._result(url, response, "login", "HTTP 401: login required")
        if 200 <= status < 300:
            if markers is not None:
                matched = _match_markers(response.body, markers, captcha=True)
                if matched is not None:
                    return self._result(url, response, matched[0], matched[1])
            return self._result(url, response, "ok", f"HTTP {status}", keep_body=True)
        if status == 403:
            matched = _match_markers(response.body, markers or AccessMarkers(), captcha=True, any_captcha=True)
            if matched is not None:
                return self._result(url, response, matched[0], f"HTTP 403: {matched[1]}")
        return self._result(url, response, "http_error", f"HTTP {status}")

    @staticmethod
    def _result(url: str, response: TransportResponse, outcome: Outcome, reason: str, *,
                keep_body: bool = False) -> FetchResult:
        return FetchResult(url=url, final_url=response.final_url, status=response.status,
                           content_type=_header(response.headers, "Content-Type"),
                           body=response.body if keep_body else None, from_cache=False,
                           outcome=outcome, reason=reason)

    def _remember_blocked(self, result: FetchResult) -> None:
        if result.outcome in _BLOCKING_OUTCOMES:
            with self._lock:
                self._blocked.setdefault(result.url, result)

    # -- cache --------------------------------------------------------------

    def _cache_key(self, url: str, kind: Kind) -> str:
        text = f"{self.generation}:{url}" if kind in ("listing", "api") else url
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _read_cache(self, key: str) -> FetchResult | None:
        meta_path = self.cache_dir / f"{key}.meta.json"
        body_path = self.cache_dir / f"{key}.body"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if _transient(meta) and int(meta.get("generation") or 0) < self.generation and not self.offline:
            return None     # a transient failure from an earlier generation is tried again
        try:
            body = body_path.read_bytes() if body_path.exists() else None
            return FetchResult(url=meta["url"], final_url=meta.get("final_url"), status=meta.get("status"),
                               content_type=meta.get("content_type"), body=body, from_cache=True,
                               outcome=meta["outcome"], reason=meta.get("reason", ""),
                               via_archive=bool(meta.get("via_archive", False)))
        except (OSError, KeyError, TypeError):
            return None

    def _write_cache(self, key: str, result: FetchResult) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        meta = {k: v for k, v in asdict(result).items() if k != "body"}
        meta["from_cache"] = False
        meta["generation"] = self.generation
        body_path = self.cache_dir / f"{key}.body"
        if result.body is not None:
            _atomic_write(body_path, result.body)
        elif body_path.exists():
            body_path.unlink()
        _atomic_write(self.cache_dir / f"{key}.meta.json", json.dumps(meta, sort_keys=True).encode("utf-8"))


def _transient(meta: Any) -> bool:
    """True for a cached timeout, network error, budget answer or 5xx."""
    if not isinstance(meta, dict):
        return False
    status = meta.get("status")
    return meta.get("outcome") in ("timeout", "network", "budget") or (
        meta.get("outcome") == "http_error" and isinstance(status, int) and 500 <= status <= 599)


def _robots_unreachable(result: FetchResult) -> bool:
    """True when robots.txt could not be read: a 5xx after back-off, a timeout, a network error or too large."""
    if result.outcome in ("timeout", "network", "too_large"):
        return True
    return result.outcome == "http_error" and result.status is not None and 500 <= result.status <= 599


def _match_markers(body: bytes, markers: AccessMarkers, *, captcha: bool,
                   any_captcha: bool = False) -> tuple[Outcome, str] | None:
    """The first access control the body shows: profile bot-check markers, then CAPTCHA challenge markers
    (with ``captcha``; with ``any_captcha``, as on a 403, the bare word ``captcha`` too), then login and
    paywall markers."""
    text = body.decode("utf-8", errors="ignore").lower()
    for marker in markers.bot_check:
        if marker and marker.lower() in text:
            return "bot_check", f"bot check marker {marker!r} found"
    if captcha:
        for form in _CAPTCHA_FORMS:
            if form in text:
                return "bot_check", f"CAPTCHA form {form!r} found"
        if _CAPTCHA_ELEMENT.search(text):
            return "bot_check", "CAPTCHA element found"
        if any_captcha and "captcha" in text:
            return "bot_check", "CAPTCHA form 'captcha' found"
    for marker in markers.login:
        if marker and marker.lower() in text:
            return "login", f"login marker {marker!r} found"
    for marker in markers.paywall:
        if marker and marker.lower() in text:
            return "paywall", f"paywall marker {marker!r} found"
    return None


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
