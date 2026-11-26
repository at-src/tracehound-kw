"""The news adapter: outlets publish stories, found from each outlet's own listings.

Discovery reads only the source's own news sitemaps, sitemap indexes, RSS and
Atom feeds, topic pages, archive pages and, where robots.txt allows, its own
site search pages; it never calls a search engine (Requirements 15.1-15.11).
Pages are read through the shared fetcher and extracted with trafilatura
(Requirements 16.1-16.8). Citations are found in Part 3; until then
``find_citations`` and ``cited_documents`` return nothing.

Profile fields checked here (Requirements 14.3, 14.5)::

    kind = "newspaper"            # news service | newspaper | broadcaster | magazine
    domains = ["exampledaily.test"]

    [discovery]                    # at least one listing method
    news_sitemap = ["https://exampledaily.test/news-sitemap.xml"]
    sitemap_index = ["https://exampledaily.test/sitemap.xml"]
    rss = ["https://exampledaily.test/feed.xml"]
    topic_pages = ["https://exampledaily.test/topics/widgets"]
    archive_pages = ["https://exampledaily.test/archive/{yyyy}/{mm}/{dd}"]
    site_search = ["https://exampledaily.test/search?q={query}&page={page}"]
    article_url_pattern = "/news/\\\\d{4}/"   # required with topic, archive or search pages

    [types]                        # URL substrings per document type
    video = ["/video/"]

    [extraction]
    favor_precision = false
    drop_selectors = [".newsletter-signup"]

    [access]                       # shared table; the news adapter also reads these
    paywall_markers = ["subscribe to continue"]
    login_markers = ["sign in to read"]
    bot_check_markers = ["are you a robot"]

Discovery methods run in the order their keys appear in ``[discovery]``,
except that site search always runs last.
"""

from __future__ import annotations

import datetime
import re
import string
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from tracehound.adapters.base import CitationContext, CitedDocument, DocumentType, Nouns, Unreadable
from tracehound.analyse.registry import ANALYSES
from tracehound.collect.dedup import MEDIA_TYPES
from tracehound.collect.fetch import AccessMarkers
from tracehound.collect.records import Candidate, DiscoveryResult, ExtractedDocument
from tracehound.config import Subject, count_mentions

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher
    from tracehound.collect.records import KnownDocuments
    from tracehound.config import CollectSettings, RelevanceSettings, Window
    from tracehound.profiles import SourceProfile

DOMAIN = "news"
NEWS_KINDS = ("news service", "newspaper", "broadcaster", "magazine")
LISTING_METHODS = ("news_sitemap", "sitemap_index", "rss", "topic_pages", "archive_pages")
SEARCH_METHOD = "site_search"
DISCOVERY_METHODS = (*LISTING_METHODS, SEARCH_METHOD)
HTML_METHODS = frozenset({"topic_pages", "archive_pages", SEARCH_METHOD})
PREFILTER_EXEMPT = frozenset({"topic_pages", SEARCH_METHOD})
DISCOVERY_KEYS = frozenset({*DISCOVERY_METHODS, "article_url_pattern"})
EXTRACTION_KEYS = frozenset({"favor_precision", "drop_selectors"})
MARKER_KEYS = {"paywall_markers": "paywall", "login_markers": "login", "bot_check_markers": "bot_check"}
ADAPTER_TABLES = frozenset({"discovery", "types", "extraction"})
LISTING_CAP_NOTE = "listing cap reached"
SEARCH_CAP_NOTE = "search page cap reached"

DOCUMENT_TYPES = (
    DocumentType("story", True, "a news story"),
    DocumentType("video", True, "a video report"),
    DocumentType("podcast", True, "a podcast episode"),
    DocumentType("opinion", True, "an opinion or comment piece"),
    DocumentType("liveblog", True, "a live blog"),
    DocumentType("primary", False, "a primary document (filing, statement, dataset) cited by coverage"),
)
_TYPE_NAMES = frozenset(t.name for t in DOCUMENT_TYPES)
_URL_DATE = re.compile(r"/(\d{4})/(\d{1,2})/(\d{1,2})(?:/|$)")
_SLUG_SPLIT = re.compile(r"[-_/.+]+")
_PUNCT = str.maketrans({c: " " for c in string.punctuation + "\u2018\u2019\u201c\u201d\u2013\u2014"})


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def normalise_headline(headline: str) -> str:
    """Lower case, punctuation removed, whitespace collapsed."""
    return " ".join(headline.casefold().translate(_PUNCT).split())


def media_rule(doc: ExtractedDocument, kept: Mapping[str, ExtractedDocument]) -> str | None:
    """A video, podcast or live blog collapses into a kept story from the same source with the same
    normalised headline; returns that story's id (the smallest when several match). Requirement 9.3."""
    if doc.type not in MEDIA_TYPES:
        return None
    headline = normalise_headline(doc.headline)
    if not headline:
        return None
    for kept_id in sorted(kept):
        other = kept[kept_id]
        if other.type == "story" and other.source == doc.source and normalise_headline(other.headline) == headline:
            return kept_id
    return None


def _host_variants(domain: str) -> set[str]:
    host = domain.strip().lower().rstrip(".")
    out = {host}
    for prefix in ("www.", "m.", "amp."):
        if host.startswith(prefix) and "." in host[len(prefix):]:
            out.add(host[len(prefix):])
    return out


def _profile_hosts(domains: Iterable[str]) -> set[str]:
    hosts: set[str] = set()
    for domain in domains:
        hosts |= _host_variants(domain)
    return hosts


def _host(url: str) -> str | None:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    return host.lower().rstrip(".") if host else None


def on_domains(url: str, domains: Sequence[str]) -> bool:
    """True when ``url``'s host is one of the domains (ignoring a leading www., m. or amp.)."""
    host = _host(url)
    return host is not None and bool(_host_variants(host) & _profile_hosts(domains))


def _slug_text(url: str) -> str:
    try:
        path = urlsplit(url).path
    except ValueError:
        return ""
    return " ".join(_SLUG_SPLIT.split(path)).strip()


def mentions_subject(text: str | None, subject: Subject, keywords: Sequence[str]) -> bool:
    """Word-bounded, case-insensitive mention of the subject's name, an alias or a keyword."""
    if not text:
        return False
    return count_mentions(text, Subject(subject.name, (*subject.aliases, *keywords))) > 0


def _url_date(url: str) -> datetime.date | None:
    match = _URL_DATE.search(urlsplit(url).path)
    if not match:
        return None
    try:
        return datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def rebuild_headline(url: str) -> str:
    """A headline from the URL slug: the last non-numeric path segment, hyphens to spaces, title case."""
    try:
        segments = [s for s in urlsplit(url).path.split("/") if s]
    except ValueError:
        segments = []
    for segment in reversed(segments):
        stem = re.sub(r"\.(html?|php|aspx?)$", "", segment, flags=re.IGNORECASE)
        words = [w for w in re.split(r"[-_+]+", stem) if w]
        if words and not all(w.isdigit() for w in words):
            return " ".join(words).title()
    return _host(url) or url


def _profile_markers(profile: SourceProfile) -> AccessMarkers:
    """The access markers in the profile's ``[access]`` table, read from its file."""
    if profile.path is None:
        return AccessMarkers()
    try:
        data = tomllib.loads(Path(profile.path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return AccessMarkers()
    access = data.get("access")
    if not isinstance(access, dict):
        return AccessMarkers()
    values: dict[str, tuple[str, ...]] = {}
    for key, name in MARKER_KEYS.items():
        raw = access.get(key, [])
        values[name] = tuple(m for m in raw if isinstance(m, str) and m) if isinstance(raw, list) else ()
    return AccessMarkers(**values)


def _string_list_problems(value: Any, field: str) -> list[str]:
    if not isinstance(value, list):
        return [f"{field}: must be a list of strings"]
    return [f"{field}: entry {i + 1} must be a non-empty string"
            for i, item in enumerate(value) if not isinstance(item, str) or not item.strip()]


# ---------------------------------------------------------------------------
# The adapter
# ---------------------------------------------------------------------------


class NewsAdapter:
    """Domain ``news``: outlets publish stories; stories cite by link and by credit."""

    domain = DOMAIN
    document_types = DOCUMENT_TYPES
    analyses = frozenset(spec.name for spec in ANALYSES if spec.domains is None or DOMAIN in spec.domains)
    citation_kinds = frozenset({"link", "credit", "first_credit"})
    nouns = Nouns(("story", "stories"), ("outlet", "outlets"))

    # -- checks ------------------------------------------------------------

    def check_profile(self, raw: Mapping[str, Any], path: Path) -> list[str]:  # noqa: ARG002
        """Problems with the news part of a profile, as ``"field: message"``. Requirements 14.3, 14.5."""
        problems: list[str] = []
        kind = raw.get("kind")
        if isinstance(kind, str) and kind not in NEWS_KINDS:
            problems.append(f"kind: must be one of {', '.join(NEWS_KINDS)}")
        domains = raw.get("domains")
        if not isinstance(domains, list) or not [d for d in domains if isinstance(d, str) and d.strip()]:
            problems.append("domains: a news profile needs at least one domain")
            domains = []
        domains = [d for d in domains if isinstance(d, str) and d.strip()]

        for key in sorted(k for k in raw if k not in ADAPTER_TABLES and k not in _SHARED_KEYS):
            problems.append(f"{key}: not a news profile field")

        problems.extend(self._check_discovery(raw.get("discovery"), domains))
        problems.extend(self._check_types(raw.get("types", {})))
        problems.extend(self._check_extraction(raw.get("extraction", {})))
        access = raw.get("access")
        if isinstance(access, Mapping):
            for key in MARKER_KEYS:
                if key in access:
                    problems.extend(_string_list_problems(access[key], f"access.{key}"))
        return problems

    @staticmethod
    def _check_discovery(table: Any, domains: Sequence[str]) -> list[str]:
        if table is None:
            return ["discovery: a news profile needs a [discovery] table with at least one of "
                    + ", ".join(DISCOVERY_METHODS)]
        if not isinstance(table, Mapping):
            return ["discovery: must be a table"]
        problems = [f"discovery.{key}: not a discovery field" for key in sorted(set(table) - DISCOVERY_KEYS)]
        present = []
        for method in DISCOVERY_METHODS:
            if method not in table:
                continue
            method_problems = _string_list_problems(table[method], f"discovery.{method}")
            problems.extend(method_problems)
            if not method_problems and table[method]:
                present.append(method)
        if not present:
            problems.append("discovery: at least one of " + ", ".join(DISCOVERY_METHODS)
                            + " must be present and non-empty")
        pattern = table.get("article_url_pattern")
        if pattern is None:
            if any(m in HTML_METHODS for m in present):
                problems.append("discovery.article_url_pattern: required with topic_pages, archive_pages "
                                "or site_search")
        elif not isinstance(pattern, str) or not pattern:
            problems.append("discovery.article_url_pattern: must be a non-empty regular expression")
        else:
            try:
                re.compile(pattern)
            except re.error as exc:
                problems.append(f"discovery.article_url_pattern: does not compile: {exc}")
        if "site_search" in present:
            for i, template in enumerate(table["site_search"]):
                where = "discovery.site_search"
                if "{query}" not in template:
                    problems.append(f"{where}: entry {i + 1} must contain {{query}}")
                leftover = template.replace("{query}", "").replace("{page}", "")
                if "{" in leftover or "}" in leftover:
                    problems.append(f"{where}: entry {i + 1} may use only {{query}} and {{page}}")
                probe = template.replace("{query}", "q").replace("{page}", "1")
                if not on_domains(probe, domains):
                    problems.append(f"{where}: entry {i + 1} must be on one of the profile's domains")
        return problems

    @staticmethod
    def _check_types(table: Any) -> list[str]:
        if not isinstance(table, Mapping):
            return ["types: must be a table"]
        problems: list[str] = []
        for key, value in table.items():
            if key not in _TYPE_NAMES or key == "primary":
                allowed = ", ".join(sorted(_TYPE_NAMES - {"primary"}))
                problems.append(f"types.{key}: not a news document type ({allowed})")
                continue
            problems.extend(_string_list_problems(value, f"types.{key}"))
        return problems

    @staticmethod
    def _check_extraction(table: Any) -> list[str]:
        if not isinstance(table, Mapping):
            return ["extraction: must be a table"]
        problems = [f"extraction.{key}: not an extraction field" for key in sorted(set(table) - EXTRACTION_KEYS)]
        if "favor_precision" in table and not isinstance(table["favor_precision"], bool):
            problems.append("extraction.favor_precision: must be true or false")
        if "drop_selectors" in table:
            problems.extend(_string_list_problems(table["drop_selectors"], "extraction.drop_selectors"))
        return problems

    def check_settings(self, raw: Mapping[str, Any]) -> list[str]:
        """The news adapter takes no ``[adapter]`` settings: every key is reported."""
        return [f"{key}: not a news adapter setting; the news adapter takes no [adapter] settings"
                for key in sorted(raw)]

    # -- discovery and reading ----------------------------------------------

    def discover(self, profile: SourceProfile, window: Window, subject: Subject, settings: CollectSettings,
                 relevance: RelevanceSettings, adapter_settings: Mapping[str, Any], fetcher: Fetcher,
                 known: KnownDocuments) -> DiscoveryResult:
        raise NotImplementedError("news discovery is not built yet")

    def read(self, candidate: Candidate, profile: SourceProfile, window: Window,
             fetcher: Fetcher) -> ExtractedDocument | Unreadable:
        raise NotImplementedError("news reading is not built yet")

    # -- sources, copies, citations -----------------------------------------

    def source_for(self, doc: ExtractedDocument, profile: SourceProfile) -> dict[str, Any]:  # noqa: ARG002
        """The outlet as a Source row."""
        return {"key": profile.key, "name": profile.name, "region": profile.region, "kind": profile.kind,
                "in_corpus": True, "access_status": profile.access.status, "access_note": profile.access.note}

    def dedup_rules(self) -> Sequence[Any]:
        return [media_rule]

    def find_citations(self, doc: ExtractedDocument, ctx: CitationContext) -> list[Any]:  # noqa: ARG002
        return []

    def cited_documents(self, citations: Sequence[Any], fetcher: Fetcher) -> list[CitedDocument]:  # noqa: ARG002
        return []


_SHARED_KEYS = frozenset({"key", "name", "adapter", "kind", "region", "domains", "aliases", "access"})


def document_type(url: str, profile: SourceProfile) -> str:
    """The first ``[types]`` entry whose URL substring occurs in ``url``; ``story`` otherwise."""
    types = profile.adapter_section.get("types", {}) or {}
    for name, substrings in types.items():
        if name in _TYPE_NAMES and any(s and s in url for s in substrings):
            return name
    return "story"


__all__ = [
    "DOCUMENT_TYPES", "DOMAIN", "NEWS_KINDS", "NewsAdapter", "document_type", "media_rule", "mentions_subject",
    "normalise_headline", "on_domains", "rebuild_headline",
]
