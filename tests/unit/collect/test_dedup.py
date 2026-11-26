"""URL canonicalisation and copy collapse (Requirements 9.1-9.10)."""

from __future__ import annotations

import dataclasses

import pytest

from tracehound.collect.dedup import (
    StoredSignature,
    canonicalise_url,
    collapse,
    jaccard_estimate,
    minhash,
    shingles,
    signature_of,
)
from tracehound.collect.records import ExtractedDocument, doc_id
from tracehound.profiles import AccessNotes, SourceProfile

TEXT_A = " ".join(f"alpha{i} beta{i} gamma{i}" for i in range(60))
TEXT_B = " ".join(f"delta{i} epsilon{i} zeta{i}" for i in range(60))


def make_doc(url: str, *, source: str = "s1", text: str = "", published_at: str | None = "2025-03-01T10:00:00Z",
             type: str = "story", external_ids: tuple[str, ...] = (), headline: str = "H") -> ExtractedDocument:
    return ExtractedDocument(
        id=doc_id(url), source=source, profile=source, url=url, canonical_url=url, external_ids=external_ids,
        headline=headline, headline_rebuilt=False, summary="", authors=(), venue=None, published_at=published_at,
        date=published_at[:10] if published_at else None, date_estimated=False, type=type, found_by="listing",
        access="direct", text=text, sentences=(), links=(), references=(), text_status="full")


PROFILE = SourceProfile(key="ex", name="Example", adapter="news", kind="newspaper", region=None,
                        domains=("example.com", "example.co.uk", "www.examplenews.org"), aliases=(),
                        access=AccessNotes("open"))


@pytest.mark.parametrize("url, profile, expected", [
    ("https://Example.COM/a?utm_source=x&b=2&a=1&FBCLID=z&gclid=1&ocid=4", None, "https://example.com/a?a=1&b=2"),
    ("https://example.com/a/#section", None, "https://example.com/a"),
    ("http://example.com:80/a", None, "http://example.com/a"),
    ("https://example.com:8443/a", None, "https://example.com:8443/a"),
    ("https://www.example.com/", None, "https://example.com/"),
    ("https://m.example.com/news/x/", None, "https://example.com/news/x"),
    ("https://amp.example.com/news/x/amp", None, "https://example.com/news/x"),
    ("https://example.com/news/x?amp=1&id=3", None, "https://example.com/news/x?id=3"),
    ("https://example.com", None, "https://example.com/"),
    ("https://m.example.co.uk/x", PROFILE, "https://example.com/x"),
    ("https://www.examplenews.org/x", PROFILE, "https://example.com/x"),
    ("https://other.org/x", PROFILE, "https://other.org/x"),
])
def test_canonicalise_url(url, profile, expected):
    """Requirements 9.1, 9.2: one canonical URL per address variant, and canonicalising twice changes nothing."""
    assert canonicalise_url(url, profile) == expected
    assert canonicalise_url(expected, profile) == expected


def test_minhash_estimates_similarity():
    """Requirement 9.4: identical texts estimate 1.0, unrelated texts near 0."""
    a, b = minhash(shingles(TEXT_A)), minhash(shingles(TEXT_B))
    assert len(a) == 128
    assert jaccard_estimate(a, minhash(shingles(TEXT_A.upper()))) == 1.0
    assert jaccard_estimate(a, b) < 0.1


def _decisions(decisions):
    return {d.id: (d.kept, d.rule) for d in decisions}


def test_collapse_rules_and_counts():
    """Requirements 9.3-9.6: canonical URL, external id, near-duplicate text; earliest kept, no chains."""
    orig = make_doc("https://a.test/1", text=TEXT_A, published_at="2025-03-01T08:00:00Z", external_ids=("doi:1",))
    same_url = dataclasses.replace(make_doc("https://a.test/1b", source="s2"), canonical_url="https://a.test/1")
    same_ext = make_doc("https://b.test/2", source="s3", external_ids=("doi:1",))
    near = make_doc("https://c.test/3", source="s4", text=TEXT_A + " extra", published_at="2025-03-01T09:00:00Z")
    # A copy of `near` by URL must point at `orig`, not at the copy.
    chained = dataclasses.replace(make_doc("https://c.test/3x", source="s5"), canonical_url="https://c.test/3")
    other = make_doc("https://d.test/4", text=TEXT_B)
    decisions, kept = collapse([chained, near, other, same_ext, same_url, orig])
    got = _decisions(decisions)
    assert got[orig.id] == (orig.id, None)
    assert got[same_url.id] == (orig.id, "canonical_url")
    assert got[same_ext.id] == (orig.id, "external_id")
    assert got[near.id] == (orig.id, "near_duplicate_text")
    assert got[chained.id] == (orig.id, "canonical_url")
    assert got[other.id] == (other.id, None)
    assert [d.id for d in decisions] == sorted(got)
    by_id = {c.doc.id: c for c in kept}
    assert set(by_id) == {orig.id, other.id}
    assert by_id[orig.id].copies == 4 and by_id[other.id].copies == 0
    assert by_id[orig.id].copy_sources == ("s2", "s3", "s4", "s5")
    assert by_id[orig.id].earliest_copy_at is None


def test_earliest_document_kept_and_earliest_copy_recorded():
    """Requirement 9.5: the earliest copy is kept; an earlier undated-original case records the copy date."""
    late = make_doc("https://a.test/late", text=TEXT_A, published_at="2025-03-02T00:00:00Z")
    early = make_doc("https://b.test/early", source="s2", text=TEXT_A, published_at="2025-03-01T00:00:00Z")
    decisions, kept = collapse([late, early])
    assert _decisions(decisions)[late.id] == (early.id, "near_duplicate_text")
    # A story beats a video version even when the video is earlier.
    video = dataclasses.replace(early, type="video")
    decisions, kept = collapse([late, video])
    assert _decisions(decisions)[video.id] == (late.id, "near_duplicate_text")
    assert kept[0].earliest_copy_at == "2025-03-01T00:00:00Z"


def test_news_service_rank_first():
    """Requirement 9.5: at equal times, the source ranked first by kind_of is kept."""
    a = make_doc("https://a.test/x", source="paper", text=TEXT_A)
    b = make_doc("https://b.test/x", source="wire", text=TEXT_A)
    decisions, _ = collapse([a, b], kind_of=lambda s: 0 if s == "wire" else 1)
    assert _decisions(decisions)[a.id] == (b.id, "near_duplicate_text")


def test_adapter_rule():
    """Requirement 9.8: an adapter rule may name a kept document; unknown ids it returns are ignored."""
    a = make_doc("https://a.test/x", headline="Same headline", text=TEXT_A)
    b = make_doc("https://b.test/y", source="s2", headline="Same headline", type="podcast", text=TEXT_B)
    c = make_doc("https://c.test/z", source="s3", headline="Other", text="")

    def same_headline(doc, kept):
        return next((k for k, d in sorted(kept.items()) if d.headline == doc.headline), None)

    decisions, _ = collapse([a, b, c], [lambda d, k: "d-unknown", same_headline])
    got = _decisions(decisions)
    assert got[b.id] == (a.id, "adapter")
    assert got[c.id] == (c.id, None)  # empty text skips the near-duplicate rule


def test_existing_signatures_never_replaced():
    """Requirements 9.7, 9.9: stored documents stay kept, and late copies collapse into them."""
    stored = make_doc("https://a.test/old", text=TEXT_A, published_at="2025-03-03T00:00:00Z")
    sig = signature_of(stored, copy_urls=("https://mirror.test/old",))
    assert sig.keys == ("https://a.test/old", "https://mirror.test/old")
    earlier_copy = make_doc("https://b.test/new", source="s2", text=TEXT_A, published_at="2025-03-01T00:00:00Z")
    by_url = make_doc("https://mirror.test/old", source="s3")
    again = make_doc("https://a.test/old", text=TEXT_A, published_at="2025-03-03T00:00:00Z")
    decisions, kept = collapse([earlier_copy, by_url, again], existing=[sig])
    got = _decisions(decisions)
    assert got[earlier_copy.id] == (stored.id, "near_duplicate_text")
    assert got[by_url.id] == (stored.id, "canonical_url")
    assert got[again.id] == (stored.id, None)
    assert kept == []
    assert collapse([], existing=[StoredSignature("d-x", ("u",), (), None)]) == ([], [])


def test_collapse_of_kept_is_idempotent():
    """Requirement 9.7: collapsing the kept documents again finds no copies."""
    docs = [make_doc(f"https://a.test/{i}", text=TEXT_A if i % 2 else TEXT_B) for i in range(4)]
    _, kept = collapse(docs)
    decisions, again = collapse([c.doc for c in kept])
    assert all(d.rule is None for d in decisions)
    assert [c.doc.id for c in again] == [c.doc.id for c in kept]
