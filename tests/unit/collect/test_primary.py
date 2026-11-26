"""Primary documents (Requirements 7.11, 11.1-11.6)."""

from __future__ import annotations

import datetime

from tracehound.collect.fetch import Fetcher
from tracehound.collect.primary import collect_primary, is_primary_host, primary_source_for
from tracehound.config import (
    CitedSourceName,
    CollectSettings,
    PrimarySettings,
    RunConfig,
    SourcesSettings,
    Subject,
    Window,
)
from tests.fakes.transport import FakeClock, FakeTransport, response


def _config(tmp_path, urls) -> RunConfig:
    return RunConfig(
        name="demo", adapter="fake", topic="t", subject=Subject("Harbour Board"),
        window=Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 31)),
        sources=SourcesSettings(("alpha",), tmp_path),
        primary=PrimarySettings(domains=("gov.test",), urls=tuple(urls)),
        cited_sources=(CitedSourceName("board", "Harbour Board", (), ("board.test",), "body"),))


def test_primary_documents_readable_unreadable_and_cited_source(tmp_path):
    """Primary URLs are read once: a readable page keeps its title, an unreadable one is kept with its reason,
    neither is counted, and a cited_sources host takes that source's key (Requirements 11.1-11.6)."""
    urls = ["https://www.gov.test/filing", "https://board.test/statement", "https://gov.test/filing"]
    clock = FakeClock()
    transport = FakeTransport(clock, {
        "https://www.gov.test/filing": [response(200, b"<html><title> Filing &amp; notes </title></html>")],
        "https://board.test/statement": [response(404, b"")],
    })
    fetcher = Fetcher(CollectSettings(), tmp_path / "cache", "tracehound/0 (+x)", 1, clock=clock,
                      transport=transport)
    docs = {d.canonical_url: d for d in collect_primary(_config(tmp_path, urls), fetcher, 1)}

    assert len(docs) == 2 and transport.urls().count("https://www.gov.test/filing") == 1
    filing = docs["https://gov.test/filing"]
    assert filing.status == "ok" and filing.document["headline"] == "Filing & notes"
    assert filing.document["type"] == "primary" and filing.document["counted"] is False
    assert filing.document["found_by"] == "primary"
    assert filing.source["key"] == "site_gov_test" and filing.source["in_corpus"] is False
    statement = docs["https://board.test/statement"]
    assert statement.status == "unreadable" and statement.reason == "http_error"
    assert statement.source["key"] == "board"


def test_is_primary_host_and_site_source(tmp_path):
    """Hosts below a primary domain or of a primary URL are primary; other hosts get a site_ source (Requirement 11.1)."""
    config = _config(tmp_path, ["https://data.example.test/set"])
    assert is_primary_host("www.gov.test", config.primary) and is_primary_host("api.gov.test", config.primary)
    assert is_primary_host("data.example.test", config.primary) and not is_primary_host("other.test", config.primary)
    assert primary_source_for("www.data.example.test", config)["key"] == "site_data_example_test"
