"""Blog, newsletter and press-office source kinds (outline spec more-adapters, Requirement 2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tracehound.adapters.news import NewsAdapter, document_type
from tracehound.profiles import AccessNotes, SourceProfile

RAW = {"key": "x", "name": "X", "adapter": "news", "domains": ["x.test"], "access": {"status": "open"},
       "discovery": {"rss": ["https://x.test/feed"]}}


@pytest.mark.parametrize("kind", ["blog", "newsletter", "press office"])
def test_web_publication_kinds_are_accepted(kind):
    """Requirement 2.1."""
    assert NewsAdapter().check_profile(RAW | {"kind": kind}, Path("x.toml")) == []


def test_press_office_documents_are_primary():
    """Requirement 2.2: a press office's documents are primary documents that stories cite, not counted."""
    def profile(kind):
        return SourceProfile(key="x", name="X", adapter="news", kind=kind, region=None, domains=("x.test",),
                             aliases=(), access=AccessNotes(status="open"))
    assert document_type("https://x.test/a", profile("press office")) == "primary"
    assert document_type("https://x.test/a", profile("blog")) == "story"