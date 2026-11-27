"""User-set API limits, the wait cap on 429 and the declared API rule (Requirements 1.3 of more-adapters; security
rules on polite fetching)."""

from __future__ import annotations

from tracehound.adapters.base import api_limits, check_api_limits
from tracehound.collect import fetch
from tracehound.config import CollectSettings
from tracehound.profiles import AccessNotes, SourceProfile


class Clock:
    def __init__(self) -> None:
        self.slept: list[float] = []

    def now(self) -> float:
        return 0.0

    def sleep(self, s: float) -> None:
        self.slept.append(s)


class Transport:
    def __init__(self, status: int, retry_after: str | None, robots: bytes = b"") -> None:
        self.status, self.retry_after, self.robots, self.urls = status, retry_after, robots, []

    def get(self, url, **kw):  # noqa: ANN001, ANN003, ANN201
        self.urls.append(url)
        if url.endswith("/robots.txt"):
            return fetch.TransportResponse(200, {"content-type": "text/plain"}, self.robots, url, False, 0)
        headers = {"retry-after": self.retry_after} if self.retry_after else {}
        return fetch.TransportResponse(self.status, headers, b"{}", url, False, 0)


def _fetcher(tmp_path, transport, **settings):
    return fetch.Fetcher(CollectSettings(**settings), tmp_path, 1, transport=transport, clock=Clock())


def test_a_long_server_wait_stops_and_names_the_wait(tmp_path):
    """A 429 asking for more than max_wait_seconds stops the host at once instead of waiting."""
    f = _fetcher(tmp_path, Transport(429, "3600"), max_wait_seconds=60)
    result = f.fetch("https://api.test/x", kind="api")
    assert result.outcome == "budget" and "3600 seconds" in result.reason
    assert all(s < 60 for s in f.clock.slept)          # only the normal spacing between requests
    assert f.fetch("https://api.test/y", kind="api").outcome == "budget"


def test_a_short_server_wait_is_waited_then_stops_after_the_retries(tmp_path):
    f = _fetcher(tmp_path, Transport(429, "5"), max_wait_seconds=60, max_retries=2)
    result = f.fetch("https://api.test/x", kind="api")
    assert result.outcome == "budget" and "2 retries" in result.reason
    assert f.clock.slept.count(5.0) == 2


def test_robots_applies_unless_the_profile_declares_api_terms(tmp_path):
    """A token alone does not skip robots.txt; only a declared API rule with the token does."""
    closed = b"User-agent: *\nDisallow: /\n"
    plain = _fetcher(tmp_path / "a", Transport(200, None, closed))
    assert plain.fetch("https://api.test/x", kind="api", authorization="Token t").outcome == "robots"
    declared = _fetcher(tmp_path / "b", Transport(200, None, closed))
    assert declared.fetch("https://api.test/x", kind="api", authorization="Token t", api_terms=True).outcome == "ok"
    assert declared.fetch("https://api.test/page", kind="page", api_terms=True).outcome == "robots"


def test_limits_come_from_the_run_settings():
    """Spec more-adapters, Requirement 7: profiles state no numbers; the run's [adapter] table sets them."""
    profile = SourceProfile(key="c", name="C", adapter="courts", kind="index", region=None, domains=(), aliases=(),
                            access=AccessNotes(status="open"), adapter_section={"api": {"access_rule": "api_terms"}})
    default = api_limits(profile, {})
    assert default.min_interval_seconds == profile.access.min_interval_seconds and default.max_per_run is None
    assert default.api_terms
    stated = api_limits(profile, {"min_interval_seconds": 1, "max_per_hour": 50, "max_per_run": 45})
    assert stated.min_interval_seconds == 1.0 and stated.max_per_run == 45
    spread = api_limits(profile, {"min_interval_seconds": 1, "max_per_hour": 50, "max_per_run": 500})
    assert spread.min_interval_seconds == 72.0          # 500 requests would pass 50 an hour, so they are spread out
    assert len(check_api_limits({"max_per_run": 0, "min_interval_seconds": -1}, "adapter")) == 2
