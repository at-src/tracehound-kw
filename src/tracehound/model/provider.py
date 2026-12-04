"""Model providers: agent handoff files, an OpenAI-compatible HTTP provider and a fake.

Every model step builds ``ModelRequest`` objects and hands them to a
``ModelProvider``. The provider comes from the run configuration
(``make_provider``); tracehound ships no keys (Requirements 20.1-20.12).

- ``AgentHandoffProvider`` writes each request to
  ``model/<stage>/<request folder>/`` for the user's agent to answer in
  ``response.txt``, and raises ``AwaitingResponse`` until it has.
- ``HttpProvider`` posts to an OpenAI-compatible ``/chat/completions``
  endpoint. The API key is read from the named environment variable at call
  time and sent only in the ``Authorization`` header; it is never stored on
  the provider, written to the run folder, logged or put in an exception.
- ``FakeProvider`` answers from a callable or a dict, for tests and offline runs.

``require_approval`` stops a stage before any call when the user asked for the
plan only, and refuses a paid provider without approval.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from tracehound.errors import AwaitingModel, NotApproved, TracehoundError, UsageError
from tracehound.model.delimit import DATA_CLOSE, DATA_OPEN
from tracehound.runs import MODEL_DIR, RESPONSE_NAME

if TYPE_CHECKING:
    from tracehound.config import HttpProviderSettings, ModelSettings

PROMPT_NAME = "prompt.txt"
INPUT_NAME = "input.json"
META_NAME = "meta.json"
USER_SEPARATOR = "----- USER -----"

HTTP_TIMEOUT = 120.0
HTTP_MAX_RETRIES = 3
HTTP_RETRY_STATUSES = frozenset({429, 503})
HTTP_MAX_RETRY_AFTER = 300.0
HTTP_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
LOOPBACK_NAMES = frozenset({"localhost"})


# ---------------------------------------------------------------------------
# Requests and responses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelRequest:
    """One model call.

    ``request_id`` is ``"<stage>-g<generation 4 digits>-<batch 4 digits>-r<rater>-h<hash>"``
    for tone and ``"claims-g<generation 4 digits>-<batch 4 digits>-h<hash>"`` for claims,
    where ``<hash>`` is ``content_hash(user)``: the same inputs give the same id,
    and a batch with other contents never reuses an older answer.
    ``attempt`` is 1, or 2 for the single retry after an invalid response.
    """

    request_id: str
    stage: str
    system: str
    user: str
    response_schema: dict[str, Any]
    attempt: int = 1


@dataclass(frozen=True)
class ModelResponse:
    """The raw answer to one request, with token counts (estimated when the provider gave none)."""

    request_id: str
    raw_text: str
    input_tokens: int | None
    output_tokens: int | None
    tokens_estimated: bool
    provider: str
    model: str | None


def content_hash(user: str) -> str:
    """The first 8 hex digits of the SHA-256 of a request's user text (instruction and delimited items)."""
    return hashlib.sha256(user.encode("utf-8")).hexdigest()[:8]


def estimate_tokens(text: str) -> int:
    """Token estimate used when a provider reports none: characters / 4, rounded up."""
    return math.ceil(len(text) / 4)


def request_tokens(request: ModelRequest) -> int:
    """Estimated input tokens of a request (system and user text)."""
    return estimate_tokens(request.system) + estimate_tokens(request.user)


def request_folder_name(request: ModelRequest) -> str:
    """``<request_id>`` for the first attempt, ``<request_id>-a2`` for the retry."""
    return request.request_id if request.attempt == 1 else f"{request.request_id}-a{request.attempt}"


def request_dir(run_dir: Path, request: ModelRequest) -> Path:
    """The folder of one request: ``<run_dir>/model/<stage>/<request folder>/``."""
    return Path(run_dir) / MODEL_DIR / request.stage / request_folder_name(request)


def prompt_text(request: ModelRequest) -> str:
    """The exact prompt as written to ``prompt.txt``: system text, a separator line, user text."""
    return f"{request.system}\n{USER_SEPARATOR}\n{request.user}\n"


def request_input(request: ModelRequest) -> dict[str, Any]:
    """The request as written to ``input.json``. Requests carry no secrets."""
    return asdict(request)


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_request_files(run_dir: Path, request: ModelRequest) -> Path:
    """Write ``prompt.txt`` and ``input.json`` for ``request``; return its folder."""
    folder = request_dir(run_dir, request)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / PROMPT_NAME).write_text(prompt_text(request), encoding="utf-8")
    write_json(folder / INPUT_NAME, request_input(request))
    return folder


class ModelCallError(TracehoundError):
    """A model call failed: HTTP error, timeout, unreadable reply or no fake answer.

    The message names the request and the failure; it never carries a key.
    """

    default_code = "model.call"


class AwaitingResponse(AwaitingModel):
    """The agent provider wrote a request whose ``response.txt`` does not exist yet."""

    def __init__(self, request_id: str, prompt_path: Path, response_path: Path) -> None:
        super().__init__(f"model request {request_id} awaits an answer in {response_path}")
        self.request_id = request_id
        self.prompt_path = prompt_path
        self.response_path = response_path


@runtime_checkable
class ModelProvider(Protocol):
    name: str
    paid: bool

    def complete(self, request: ModelRequest) -> ModelResponse: ...


# ---------------------------------------------------------------------------
# Agent handoff
# ---------------------------------------------------------------------------


class AgentHandoffProvider:
    """Hands requests to the user's agent through files in the run folder.

    ``complete`` writes ``prompt.txt``, ``input.json`` and ``meta.json``
    (status ``pending``) under ``model/<stage>/<request folder>/``. Once the
    agent has written ``response.txt`` there, ``complete`` returns its text with
    estimated token counts and sets the status to ``answered``; until then it
    raises ``AwaitingResponse``.
    """

    name = "agent"
    paid = False

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = Path(run_dir)
        self._sent: set[str] = set()

    def _reopen_failed(self, request: ModelRequest) -> None:
        """Let the agent answer again a request that failed in an earlier stage run.

        When the retry folder's status is ``failed`` (no valid answer after
        both attempts), each attempt's rejected ``response.txt`` is kept as
        ``response.rejected-<n>.txt`` and its status set back to ``pending``,
        so the resend raises ``AwaitingResponse``. Error files are kept and
        request ids stay the same.
        """
        retry = replace(request, attempt=2)
        if read_json(request_dir(self.run_dir, retry) / META_NAME).get("status") != "failed":
            return
        for attempt in (request, retry):
            folder = request_dir(self.run_dir, attempt)
            meta = read_json(folder / META_NAME)
            if meta.get("status") not in ("invalid", "failed"):
                continue
            response_path = folder / RESPONSE_NAME
            if response_path.is_file():
                n = 1
                while (folder / f"response.rejected-{n}.txt").exists():
                    n += 1
                response_path.replace(folder / f"response.rejected-{n}.txt")
            meta["status"] = "pending"
            write_json(folder / META_NAME, meta)

    def complete(self, request: ModelRequest) -> ModelResponse:
        if request.attempt == 1 and request_folder_name(request) not in self._sent:
            self._reopen_failed(request)
        self._sent.add(request_folder_name(request))
        folder = write_request_files(self.run_dir, request)
        meta_path = folder / META_NAME
        response_path = folder / RESPONSE_NAME
        meta = read_json(meta_path)
        meta.update({"request_id": request.request_id, "stage": request.stage,
                     "attempt": request.attempt, "provider": self.name})
        if not response_path.is_file():
            meta["status"] = "pending"
            write_json(meta_path, meta)
            raise AwaitingResponse(request.request_id, folder / PROMPT_NAME, response_path)
        raw = response_path.read_text(encoding="utf-8", errors="replace")
        if meta.get("status") in (None, "pending"):
            meta["status"] = "answered"
        write_json(meta_path, meta)
        return ModelResponse(request_id=request.request_id, raw_text=raw,
                             input_tokens=request_tokens(request), output_tokens=estimate_tokens(raw),
                             tokens_estimated=True, provider=self.name, model=None)

    def __repr__(self) -> str:
        return f"AgentHandoffProvider(run_dir={str(self.run_dir)!r})"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def is_loopback_host(host: str | None) -> bool:
    """Whether ``host`` is ``localhost`` or a loopback address (127.0.0.0/8, ::1)."""
    if not host:
        return False
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _retry_delay(retry_after: str | None, retry: int) -> float:
    if retry_after:
        try:
            return min(max(float(retry_after.strip()), 0.0), HTTP_MAX_RETRY_AFTER)
        except ValueError:
            pass
    return float(2 ** retry)


def _usage_int(usage: Mapping[str, Any], key: str) -> int | None:
    value = usage.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class HttpProvider:
    """OpenAI-compatible chat completions over HTTP, with ``urllib.request`` only.

    ``paid`` comes from the settings (default true). ``paid = false`` is
    accepted only for a loopback ``base_url``. The key is read from
    ``os.environ[api_key_env]`` on every call; with ``api_key_env = None`` no
    ``Authorization`` header is sent.
    """

    name = "http"

    def __init__(self, settings: HttpProviderSettings, *,
                 sleep: Callable[[float], None] = time.sleep,
                 timeout: float = HTTP_TIMEOUT) -> None:
        parts = urllib.parse.urlsplit(settings.base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise UsageError("model.http.base_url must be an http or https URL with a host",
                             code="usage.model", field="model.http.base_url")
        if not settings.paid and not is_loopback_host(parts.hostname):
            raise UsageError("model.http.paid = false is allowed only for a local server "
                             "(127.0.0.1, ::1 or localhost); a remote provider counts as paid",
                             code="usage.model", field="model.http.paid")
        self.base_url = settings.base_url.rstrip("/")
        self.model = settings.model
        self.api_key_env = settings.api_key_env
        self.paid = settings.paid
        self.temperature = settings.temperature
        self._sleep = sleep
        self._timeout = timeout

    def __repr__(self) -> str:
        return (f"HttpProvider(base_url={self.base_url!r}, model={self.model!r}, "
                f"api_key_env={self.api_key_env!r}, paid={self.paid!r})")

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key_env is not None:
            key = os.environ.get(self.api_key_env)
            if not key:
                raise UsageError(f"environment variable {self.api_key_env} is not set; "
                                 "set it to the provider's API key", code="usage.model_key",
                                 field="model.http.api_key_env")
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _body(self, request: ModelRequest) -> bytes:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": request.system},
                         {"role": "user", "content": request.user}],
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
        }
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def complete(self, request: ModelRequest) -> ModelResponse:
        url = f"{self.base_url}/chat/completions"
        body = self._body(request)
        retry = 0
        while True:
            http_request = urllib.request.Request(url, data=body, headers=self._headers(), method="POST")
            status, retry_after, data, failure = self._send(http_request)
            if status in HTTP_RETRY_STATUSES and retry < HTTP_MAX_RETRIES:
                retry += 1
                self._sleep(_retry_delay(retry_after, retry))
                continue
            if failure is not None:
                raise ModelCallError(f"model request {request.request_id} failed: {failure}")
            return self._response(request, data)

    def _send(self, http_request: urllib.request.Request) -> tuple[int | None, str | None, bytes, str | None]:
        """Send once; return (status, Retry-After, body, failure text or None). Never raises for HTTP errors."""
        try:
            with urllib.request.urlopen(http_request, timeout=self._timeout) as reply:  # noqa: S310 (scheme checked)
                return reply.status, None, reply.read(HTTP_MAX_RESPONSE_BYTES + 1), None
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            exc.close()
            return exc.code, retry_after, b"", f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", None) or type(exc).__name__
            return None, None, b"", f"connection failed ({reason})"

    def _response(self, request: ModelRequest, data: bytes) -> ModelResponse:
        if len(data) > HTTP_MAX_RESPONSE_BYTES:
            raise ModelCallError(f"model request {request.request_id} failed: response larger than "
                                 f"{HTTP_MAX_RESPONSE_BYTES} bytes")
        try:
            reply = json.loads(data.decode("utf-8"))
            content = reply["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            raise ModelCallError(f"model request {request.request_id} failed: "
                                 "reply is not a chat completion") from None
        if not isinstance(content, str):
            raise ModelCallError(f"model request {request.request_id} failed: reply has no text content")
        usage = reply.get("usage") if isinstance(reply.get("usage"), dict) else {}
        input_tokens = _usage_int(usage, "prompt_tokens")
        output_tokens = _usage_int(usage, "completion_tokens")
        estimated = input_tokens is None or output_tokens is None
        if input_tokens is None:
            input_tokens = request_tokens(request)
        if output_tokens is None:
            output_tokens = estimate_tokens(content)
        model = reply.get("model") if isinstance(reply.get("model"), str) else self.model
        return ModelResponse(request_id=request.request_id, raw_text=content,
                             input_tokens=input_tokens, output_tokens=output_tokens,
                             tokens_estimated=estimated, provider=self.name, model=model)


# ---------------------------------------------------------------------------
# Fake
# ---------------------------------------------------------------------------


def quoted_items(user: str) -> list[dict[str, Any]]:
    """The items of the delimited block in a user message, or ``[]`` when there is none."""
    start = user.find(DATA_OPEN)
    end = user.rfind(DATA_CLOSE)
    if start < 0 or end <= start:
        return []
    try:
        items = json.loads(user[start + len(DATA_OPEN):end])
    except json.JSONDecodeError:
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def neutral_answer(request: ModelRequest) -> str:
    """The default fake answer: score 0 for every tone item, one neutral claim per group, no claims merged."""
    items = quoted_items(request.user)
    if request.request_id.startswith("claims-merge-"):
        return json.dumps({"merge": []})
    if request.stage == "tone":
        return json.dumps({"scores": [{"id": item.get("id"), "score": 0} for item in items]})
    return json.dumps({"claims": [{"group_id": item.get("group_id"), "is_claim": True,
                                   "label": "statement about the subject"} for item in items]})


class FakeProvider:
    """Answers from a callable ``request -> str`` or a dict ``request_id -> str``; free.

    Without answers it returns ``neutral_answer``. Every request is kept in ``calls``.
    """

    name = "fake"
    paid = False

    def __init__(self, answers: Callable[[ModelRequest], str] | Mapping[str, str] | None = None) -> None:
        self._answers = answers if answers is not None else neutral_answer
        self.calls: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        if callable(self._answers):
            raw = self._answers(request)
        else:
            try:
                raw = self._answers[request.request_id]
            except KeyError:
                raise ModelCallError(f"model request {request.request_id} failed: "
                                     "the fake provider has no answer for it") from None
        return ModelResponse(request_id=request.request_id, raw_text=raw,
                             input_tokens=request_tokens(request), output_tokens=estimate_tokens(raw),
                             tokens_estimated=True, provider=self.name, model="fake")

    def __repr__(self) -> str:
        return "FakeProvider()"


def make_provider(settings: ModelSettings, run_dir: Path) -> ModelProvider:
    """The provider the run configuration names."""
    if settings.provider == "agent":
        return AgentHandoffProvider(run_dir)
    if settings.provider == "http":
        if settings.http is None:
            raise UsageError("model.provider = \"http\" needs a [model.http] table",
                             code="usage.model", field="model.http")
        return HttpProvider(settings.http)
    if settings.provider == "fake":
        return FakeProvider()
    raise UsageError("model.provider must be one of agent, http or fake", code="usage.model",
                     field="model.provider")


# ---------------------------------------------------------------------------
# Plan and approval
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """The calls a stage is about to make: request count and estimated input tokens (characters / 4)."""

    requests: int
    input_tokens: int

    @classmethod
    def for_requests(cls, requests: Iterable[ModelRequest]) -> Plan:
        reqs = list(requests)
        return cls(requests=len(reqs), input_tokens=sum(request_tokens(r) for r in reqs))

    def describe(self) -> str:
        return f"{self.requests} model requests, about {self.input_tokens} input tokens"


class PlanOnly(Exception):  # noqa: N818 (a signal, not an error)
    """Raised by ``require_approval`` with ``--plan-only``; the stage ends OK showing ``plan`` with no call."""

    def __init__(self, plan: Plan) -> None:
        super().__init__(plan.describe())
        self.plan = plan


def require_approval(provider: ModelProvider, plan: Plan, *, approved: bool, plan_only: bool) -> None:
    """Stop before any call when only the plan is wanted, or when a paid call lacks approval.

    ``plan_only`` raises ``PlanOnly``; a paid provider without ``approved``
    raises ``NotApproved`` with the plan in the message. Otherwise returns.
    """
    if plan_only:
        raise PlanOnly(plan)
    if provider.paid and not approved:
        raise NotApproved(f"provider {provider.name} is paid and the stage plans {plan.describe()}; "
                          "rerun with --approve-model-calls to make these calls, or --plan-only to see the plan")
