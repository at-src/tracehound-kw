"""The Wikipedia adapter: articles and the sources their references cite (outline spec more-adapters,
Requirement 3).

Domain ``wiki``: a wiki publishes articles; an article cites the sources its
references link to, and the other collected articles it links to. Articles
are read from their public ``/wiki/<title>`` pages through the shared fetcher,
which follows Wikipedia's robots.txt (the ``/w/`` and ``/api/`` paths are not
used). Seeds are article titles (``seeds = ["Transformer (deep learning)"]``).

Each article is read once: the title, the lead and body paragraphs as text
(reference markers removed), and its date as the page-creation date from the
article's ``?action=info`` view (undated when it cannot be read). Every external link in the reference list becomes a ``link``
citation, which the citation core resolves to the cited site's Source by host,
or to a collected document when the URL is one. Links to other seed articles
become links between the collected articles.
"""

from __future__ import annotations

import dataclasses
import datetime
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.adapters.base import CitationContext, CitedDocument, DocumentType, Nouns, Unreadable
from tracehound.analyse.citations import Citation
from tracehound.analyse.sentences import split_sentences
from tracehound.collect.records import Candidate, DiscoveryResult, ExtractedDocument, Link, MethodReport, doc_id

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher
    from tracehound.collect.records import KnownDocuments
    from tracehound.config import CollectSettings, RelevanceSettings, Subject, Window
    from tracehound.profiles import SourceProfile

DOMAIN = "wiki"
DOCUMENT_TYPES = (DocumentType("article", True, "an encyclopedia article"),
                  DocumentType("primary", False, "a primary document cited by articles"))
SETTINGS_KEYS = frozenset({"seeds", "language"})
_LANG = re.compile(r"^[a-z]{2,3}(-[a-z]+)?$")
_MARKER = re.compile(r"\[\d+\]|\[[a-z]\]|\[citation needed\]")
_CREATED = re.compile(r"Date of page creation\s*</th>\s*<td[^>]*>\s*(?:<a[^>]*>)?\s*\d{1,2}:\d{2},\s*(\d{1,2} \w+ \d{4})")


def article_url(language: str, title: str) -> str:
    return f"https://{language}.wikipedia.org/wiki/" + urllib.parse.quote(title.strip().replace(" ", "_"), safe="_()',-")


class WikiAdapter:
    """Domain ``wiki``: a wiki publishes articles; articles cite the sources in their references."""

    domain = DOMAIN
    document_types = DOCUMENT_TYPES
    analyses = frozenset({"citations", "claims", "resolution", "rank", "timeline", "statements", "findings"})
    citation_kinds = frozenset({"link"})
    nouns = Nouns(("article", "articles"), ("wiki", "wikis"))

    def check_profile(self, raw: Mapping[str, Any], path: Path) -> list[str]:  # noqa: ARG002
        problems = [] if raw.get("kind") == "encyclopedia" else ["kind: a wiki profile has kind encyclopedia"]
        shared = {"key", "name", "adapter", "kind", "region", "domains", "aliases", "access"}
        problems += [f"{k}: not a wiki profile field" for k in sorted(set(raw) - shared)]
        domains = raw.get("domains")
        if not isinstance(domains, list) or not all(isinstance(d, str) and d.endswith("wikipedia.org") for d in domains):
            problems.append("domains: must list Wikipedia domains such as en.wikipedia.org")
        return problems

    def check_settings(self, raw: Mapping[str, Any]) -> list[str]:
        problems = [f"adapter.{k}: not a wiki setting" for k in sorted(set(raw) - SETTINGS_KEYS)]
        seeds = raw.get("seeds")
        if not isinstance(seeds, list) or not seeds or not all(isinstance(s, str) and s.strip() for s in seeds):
            problems.append("adapter.seeds: must be a non-empty list of article titles")
        if not _LANG.match(str(raw.get("language", "en"))):
            problems.append("adapter.language: must be a Wikipedia language code such as en")
        return problems

    def discover(self, profile: SourceProfile, window: Window, subject: Subject,  # noqa: ARG002
                 settings: CollectSettings, relevance: RelevanceSettings,  # noqa: ARG002
                 adapter_settings: Mapping[str, Any], fetcher: Fetcher,  # noqa: ARG002
                 known: KnownDocuments) -> DiscoveryResult:
        language = str(adapter_settings.get("language", "en"))
        result = DiscoveryResult()
        report = MethodReport("seeds")
        for title in adapter_settings.get("seeds") or []:
            url = article_url(language, title)
            report.entries_seen += 1
            if url in known.canonical_urls and doc_id(url) not in known.retry_ids:
                result.skipped_known += 1
                continue
            result.candidates.append(Candidate(source=profile.key, url=url, canonical_url=url, listed_date=None,
                                               listed_title=title, method="seeds", listing_url=None,
                                               payload_path=None, found_by="seed"))
            report.candidates_added += 1
        report.listings_tried = 1
        result.methods = [report]
        return result

    def read(self, candidate: Candidate, profile: SourceProfile, window: Window,  # noqa: ARG002
             fetcher: Fetcher) -> ExtractedDocument | Unreadable:
        fetched = fetcher.fetch(candidate.url, kind="page", host_interval=profile.access.min_interval_seconds)
        if fetched.outcome != "ok" or not fetched.body:
            return Unreadable(candidate, fetched.outcome if fetched.outcome != "ok" else "unreadable",
                              None if fetched.outcome == "robots" else fetched)
        try:
            doc = parse_article(fetched.body, candidate, profile)
        except Exception:  # noqa: BLE001 - a page that cannot be parsed is recorded as unreadable
            return Unreadable(candidate, "unreadable", fetched)
        # The article's date is its page-creation date, from the page-information view that robots.txt allows
        # (spec more-adapters, Requirement 6). Without it the article stays undated.
        info = fetcher.fetch(candidate.url + "?action=info", kind="page",
                             host_interval=profile.access.min_interval_seconds)
        day = creation_date(info.body) if info.outcome == "ok" and info.body else None
        return dataclasses.replace(doc, date=day.isoformat() if day else None)

    def source_for(self, doc: ExtractedDocument, profile: SourceProfile) -> dict[str, Any]:  # noqa: ARG002
        return {"key": profile.key, "name": profile.name, "region": profile.region, "kind": profile.kind,
                "in_corpus": True, "access_status": profile.access.status, "access_note": profile.access.note}

    def dedup_rules(self) -> Sequence[Any]:
        return []

    def find_citations(self, doc: ExtractedDocument, ctx: CitationContext) -> list[Citation]:  # noqa: ARG002
        return [Citation(from_id=doc.id, to_document=None, to_source=None, kind="link", resolution="url",
                         evidence=link.href, href=link.href) for link in doc.links]

    def cited_documents(self, citations: Sequence[Any], fetcher: Fetcher) -> list[CitedDocument]:  # noqa: ARG002
        return []


def creation_date(body: bytes) -> datetime.date | None:
    """The "Date of page creation" from an article's page-information view, or ``None``."""
    match = _CREATED.search(body.decode("utf-8", errors="replace"))
    if match is None:
        return None
    try:
        return datetime.datetime.strptime(match.group(1), "%d %B %Y").date()
    except ValueError:
        return None


def parse_article(body: bytes, candidate: Candidate, profile: SourceProfile) -> ExtractedDocument:
    """One article page: title, paragraphs, last-edited date, reference links and links to other articles."""
    import lxml.html  # noqa: PLC0415 - lxml comes with trafilatura

    tree = lxml.html.fromstring(body)
    for node in tree.xpath("//sup[contains(@class,'reference')] | //style | //script"):
        node.drop_tree()
    title = " ".join(tree.xpath("string(//h1[@id='firstHeading'])").split()) or str(candidate.listed_title or "")
    content = tree.xpath("//div[contains(@class,'mw-parser-output')]")
    paragraphs = []
    if content:
        for p in content[0].xpath("./p | ./section/p"):
            text = _MARKER.sub("", " ".join(p.text_content().split()))
            if text:
                paragraphs.append(text)
    text = "\n\n".join(paragraphs)
    sentences = split_sentences(text) if text else []
    base = candidate.url
    links: list[Link] = []
    seen: set[str] = set()
    for a in tree.xpath("//ol[contains(@class,'references')]//a[contains(@class,'external')][@href]"):
        href = urllib.parse.urljoin(base, a.get("href"))
        if href.startswith(("http://", "https://")) and href not in seen:
            seen.add(href)
            links.append(Link(href, " ".join(a.text_content().split()), None))
    host = urllib.parse.urlsplit(base).netloc
    # Article links may be written as /wiki/<title>, ./<title> or absolute URLs.
    for a in (content[0] if content else tree).xpath(".//a[@href]"):
        href = urllib.parse.urljoin(base, a.get("href").split("#")[0])
        parts = urllib.parse.urlsplit(href)
        if parts.netloc == host and parts.path.startswith("/wiki/") and ":" not in parts.path[len("/wiki/"):] \
                and not parts.query and href != base and href not in seen:
            seen.add(href)
            links.append(Link(href, " ".join(a.text_content().split()), None))
    return ExtractedDocument(
        id=doc_id(candidate.canonical_url), source=profile.key, profile=profile.key, url=candidate.url,
        canonical_url=candidate.canonical_url, external_ids=(), headline=title, headline_rebuilt=False,
        summary=sentences[0] if sentences else "", authors=(), venue=None, published_at=None,
        date=None, date_estimated=False, type="article", found_by=candidate.found_by,
        access=candidate.access, text=text, sentences=(title, *sentences), links=tuple(links), references=(),
        text_status="full" if len(text) >= 600 else "partial")


__all__ = ["WikiAdapter", "article_url", "parse_article"]