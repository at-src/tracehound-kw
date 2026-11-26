"""Property 7: polite fetching over random request sequences (Requirements 7.1, 7.3, 7.4, 7.5, 7.6)."""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.fakes.transport import FakeClock, FakeTransport, response
from tracehound.collect.fetch import Fetcher, user_agent
from tracehound.config import CollectSettings

HOSTS = ("a.test", "b.test", "c.test")
REPLIES = st.sampled_from([200, 404, 429, 503])


# tracehound-v1 Property 7: Polite fetching
@settings(max_examples=100, deadline=None)
@given(
    calls=st.lists(st.tuples(st.sampled_from(HOSTS), st.integers(0, 5), st.lists(REPLIES, min_size=1, max_size=6)),
                   min_size=1, max_size=12),
    interval=st.floats(0.0, 5.0),
    max_retries=st.integers(0, 4),
)
def test_property_07_polite_fetching(calls, interval, max_retries):
    """Requirements 7.1, 7.3-7.6: spacing per host holds, the user agent never changes, and no call sends
    more than max_retries + 1 requests."""
    ua = user_agent()
    clock = FakeClock()
    transport = FakeTransport(clock)
    config = CollectSettings(default_min_interval_seconds=interval, max_retries=max_retries)
    with tempfile.TemporaryDirectory() as tmp:
        fetcher = Fetcher(config, Path(tmp), ua, 1, clock=clock, transport=transport)
        for host, path, statuses in calls:
            url = f"https://{host}/{path}"
            transport.replies[url] = [response(s, b"") for s in statuses]
            before = len(transport.requests)
            fetcher.fetch(url, kind="page")
            sent = [r for r in transport.requests[before:] if not r.url.endswith("/robots.txt")]
            assert len(sent) <= max_retries + 1

    expected = max(1.0, interval)
    last: dict[str, float] = {}
    for request in transport.requests:
        assert request.headers == {"User-Agent": ua}
        host = request.url.split("/")[2]
        if host in last:
            assert request.time - last[host] >= expected - 1e-9
        last[host] = request.time
