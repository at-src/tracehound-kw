"""Small adapters for the registry tests, loaded through test entry points.

They implement the interface shape only; their operations do no work.
"""

from __future__ import annotations

from tracehound.adapters.base import DocumentType, Nouns

# Analysis names and domains standing in for the analysis registry in these tests.
ANALYSES = {"citations": None, "claims": None, "tone": frozenset({"news", "posts", "files"}), "rank": None}


class SampleAdapter:
    domain = "samples"
    document_types = (
        DocumentType("note", True, "a sample note"),
        DocumentType("primary", False, "a primary document"),
    )
    analyses = frozenset({"citations", "rank"})
    citation_kinds = frozenset({"link", "credit"})
    nouns = Nouns(("note", "notes"), ("writer", "writers"))

    def check_profile(self, raw, path):
        return []

    def check_settings(self, raw):
        return []

    def discover(self, profile, window, subject, settings, relevance, adapter_settings, fetcher, known):
        return None

    def read(self, candidate, profile, window, fetcher):
        return None

    def source_for(self, doc, profile):
        return None

    def dedup_rules(self):
        return []

    def find_citations(self, doc, ctx):
        return []

    def cited_documents(self, citations, fetcher):
        return []


class OtherAdapter(SampleAdapter):
    domain = "news"
    analyses = frozenset({"citations", "tone"})


class NoPrimaryAdapter(SampleAdapter):
    document_types = (DocumentType("note", True, "a sample note"),)


class BrokenAdapter(SampleAdapter):
    """Fails several checks at once."""

    document_types = (DocumentType("note", True, "a sample note"),)
    analyses = frozenset({"tone", "astrology"})
    citation_kinds = frozenset({"link", "hug"})


def raising_factory():
    raise RuntimeError("cannot start")


NOT_CALLABLE = 42
