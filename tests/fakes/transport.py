"""Fake transport and clock for fetcher tests."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from tracehound.collect.fetch import TransportResponse


class FakeClock:
    """Time moves only when something sleeps."""

    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if seconds > 0:
            self.t += seconds


@dataclass
class Request:
    url: str
    headers: dict[str, str]
    time: float
    max_bytes: int


Reply = TransportResponse | Exception | Callable[[], TransportResponse]


def response(status: int = 200, body: bytes = b"ok", headers: Mapping[str, str] | None = None, *,
             url: str = "", truncated: bool = False) -> TransportResponse:
    return TransportResponse(status=status, headers=dict(headers or {"Content-Type": "text/html"}), body=body,
                             final_url=url, truncated=truncated, redirects=0)


@dataclass
class FakeTransport:
    """Answers from a table of URL -> list of replies (the last reply repeats). Unknown robots.txt is 404."""

    clock: FakeClock
    replies: dict[str, list[Reply]] = field(default_factory=dict)
    requests: list[Request] = field(default_factory=list)

    def get(self, url, *, headers, max_bytes, max_redirects, timeout):  # noqa: ANN001, ANN201
        self.requests.append(Request(url, dict(headers), self.clock.now(), max_bytes))
        queue = self.replies.get(url)
        if not queue:
            if url.endswith("/robots.txt"):
                return response(404, b"", url=url)
            return response(200, b"<html>page</html>", url=url)
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return reply()
        return reply

    def urls(self) -> list[str]:
        return [r.url for r in self.requests]
