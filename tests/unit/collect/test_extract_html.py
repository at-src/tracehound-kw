"""Tests for HTML extraction (Requirements 16.1-16.8, 48.7)."""

from __future__ import annotations

import datetime
from pathlib import Path

from tracehound.adapters.base import Unreadable
from tracehound.analyse.sentences import split_sentences
from tracehound.collect.extract_html import extract_html, selector_xpath
from tracehound.collect.fetch import AccessMarkers, FetchResult
from tracehound.config import Window

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "news"
WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))
URL = "https://exampledaily.test/news/2025/03/02/fenwick-opens-bridge"


def fetched(body: bytes, content_type: str = "text/html") -> FetchResult:
    return FetchResult(url=URL, final_url=URL, status=200, content_type=content_type, body=body,
                       from_cache=False, outcome="ok", reason="HTTP 200")


def test_metadata_text_and_links():
    """Requirements 16.1-16.4: title, description, bylines, date, canonical URL, text without scripts, links."""
    notes: list[str] = []
    page = extract_html(fetched((FIXTURES / "article-full.html").read_bytes()), WINDOW, notes,
                        drop_selectors=(".newsletter", "div > p"))
    assert page.title == "Fenwick opens bridge"
    assert page.description.startswith("Mayor Orlo Fenwick")
    assert page.authors == ("Pat Example", "Sam Sample")
    assert (page.published_at, page.date) == ("2025-03-02T23:30:00Z", datetime.date(2025, 3, 2))
    assert page.canonical_url == "https://www.exampledaily.test/news/2025/03/02/fenwick-opens-bridge"
    assert "document.write" not in page.text and "font-weight" not in page.text and "newsletter" not in page.text
    sentences = split_sentences(page.text)
    hrefs = {link.href: link for link in page.links}
    planning = hrefs["https://exampledaily.test/news/2025/02/20/fenwick-plans-bridge"]
    assert planning.anchor_text == "planning office" and "planning office" in sentences[planning.sentence_index]
    assert any("not a supported selector" in n for n in notes)


def test_no_metadata_and_empty_text():
    """Requirements 16.5, 16.8: a page without title or date gives None for both; no text is unreadable."""
    page = extract_html(fetched((FIXTURES / "article-bare.html").read_bytes()), WINDOW, [])
    assert (page.title, page.date, page.published_at, page.authors) == (None, None, None, ())
    assert page.text.startswith("Orlo Fenwick named a new deputy")
    empty = extract_html(fetched(b"<html><body><script>run()</script></body></html>"), WINDOW, [])
    assert isinstance(empty, Unreadable) and empty.reason == "empty_text"
    assert extract_html(fetched(b""), WINDOW, []).reason == "empty_text"


def test_access_markers_and_charset():
    """Requirement 48.7: access markers in the body are reported; the declared charset is used."""
    body = ("<html><body><p>Caf\u00e9 owners met Orlo Fenwick on Monday to talk about the harbour plans "
            "and the ferry timetable.</p><p>Subscribe to keep reading.</p></body></html>").encode("latin-1")
    notes: list[str] = []
    page = extract_html(fetched(body, "text/html; charset=ISO-8859-1"), WINDOW, notes,
                        markers=AccessMarkers(paywall=("subscribe to keep reading",)))
    assert page.access_markers == ("subscribe to keep reading",)
    assert "Caf\u00e9" in page.text and notes


def test_selector_xpath():
    """Requirement 16.1: simple drop selectors map to XPath; others are refused."""
    assert selector_xpath("aside") == "//aside"
    assert selector_xpath("#promo") == "//*[@id='promo']"
    assert "newsletter" in selector_xpath("div.newsletter")
    assert selector_xpath("div > p") is None
