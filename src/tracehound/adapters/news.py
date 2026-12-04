"""The news adapter: outlets publish stories, found from each outlet's own listings.

Discovery reads only the source's own news sitemaps, sitemap indexes, RSS and
Atom feeds, topic pages, archive pages and, where robots.txt allows, its own
site search pages; it never calls a search engine (Requirements 15.1-15.11).
Pages are read through the shared fetcher and extracted with trafilatura
(Requirements 16.1-16.8). Citations are body links and attribution phrases
around source names (Requirements 17.1-17.10); the phrases and the shipped
names of major wire services and agencies are in ``lexicons/``.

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
import functools
import re
import string
import tomllib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from tracehound.adapters.base import CitationContext, CitedDocument, DocumentType, Nouns, Unreadable
from tracehound.analyse.citations import Citation
from tracehound.analyse.registry import ANALYSES
from tracehound.analyse.sentences import split_sentences
from tracehound.collect.dedup import MEDIA_TYPES, canonicalise_url
from tracehound.collect.extract_html import HtmlExtraction, extract_html
from tracehound.collect.fetch import AccessMarkers
from tracehound.collect.listings import (
    expand_archive_template,
    expand_site_search,
    read_html_listing,
    read_news_sitemap,
    read_rss,
    read_sitemap_index,
    to_local_date,
)
from tracehound.collect.records import (
    Candidate,
    DiscoveryResult,
    ExtractedDocument,
    Link,
    ListingEntry,
    MethodReport,
    doc_id,
)
from tracehound.collect.wayback import (
    ARCHIVED,
    WAYBACK_METHOD,
    fallback_applies,
    read_with_fallback,
    wayback_listing_entries,
)
from tracehound.config import CitedSourceName, Subject, count_mentions

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher, FetchResult
    from tracehound.collect.records import KnownDocuments
    from tracehound.config import CollectSettings, RelevanceSettings, Window
    from tracehound.profiles import SourceProfile

DOMAIN = "news"
NEWS_KINDS = ("news service", "newspaper", "broadcaster", "magazine", "blog", "newsletter", "press office")
# A press office publishes primary documents (press releases, statements) that coverage cites; they are not counted.
PRIMARY_KINDS = frozenset({"press office"})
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


# ---------------------------------------------------------------------------
# Links that are never citations
# ---------------------------------------------------------------------------

# Link targets that are page furniture, not citations: app-store and app
# download links, share and intent URLs, bare search pages and link
# shorteners (no shortener is resolved to its target, so all are dropped).
# Each entry is (host, path rule, subdomains included). A path rule of None
# matches any path, "/" matches only the root page, and any other value is a
# path prefix that ends at "/", "." or the end of the path (case-insensitive).
# Posts such as x.com/<user>/status/<id> are kept: a post can be where a claim
# started.
NON_CITATION_LINKS: tuple[tuple[str, str | None, bool], ...] = (
    # app download and app store links
    ("onelink.me", None, True), ("onelink.to", None, False), ("apps.apple.com", None, False),
    ("itunes.apple.com", None, False), ("play.google.com", None, False),
    # share and intent URLs
    ("twitter.com", "/intent", False), ("x.com", "/intent", False), ("twitter.com", "/share", False),
    ("facebook.com", "/sharer", False), ("facebook.com", "/dialog", False),
    ("linkedin.com", "/shareArticle", False), ("linkedin.com", "/sharing", False),
    ("reddit.com", "/submit", False), ("wa.me", None, False), ("api.whatsapp.com", "/send", False),
    ("pinterest.com", "/pin/create", False),
    # bare search pages
    ("google.com", "/search", False), ("google.com", "/", False), ("bing.com", "/search", False),
    ("news.google.com", "/", False), ("news.google.com", "/topics", False), ("news.google.com", "/search", False),
    ("news.google.com", "/home", False),
    # link shorteners
    ("t.co", None, False), ("bit.ly", None, False), ("ow.ly", None, False), ("buff.ly", None, False),
)
NON_CITATION_SCHEMES = frozenset({"mailto"})


def _path_matches(path: str, rule: str | None) -> bool:
    if rule is None:
        return True
    if rule == "/":
        return path in ("", "/")
    return re.match(re.escape(rule.lower()) + r"(?:[/.]|$)", path.lower()) is not None


def is_non_citation(href: str) -> bool:
    """True when ``href`` is in ``NON_CITATION_LINKS`` or uses a scheme in ``NON_CITATION_SCHEMES``."""
    try:
        parts = urlsplit(href.strip())
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if parts.scheme.lower() in NON_CITATION_SCHEMES:
        return True
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix) and "." in host[len(prefix):]:
            host = host[len(prefix):]
            break
    for rule_host, path_rule, subdomains in NON_CITATION_LINKS:
        if host == rule_host or (subdomains and host.endswith("." + rule_host)):
            if _path_matches(parts.path, path_rule):
                return True
    return False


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

    # -- seeds -------------------------------------------------------------

    def seed_reader(self, urls: Sequence[str]) -> Any:
        """The ``seed_reader`` hook ``collect`` calls for these seed URLs (Requirements 46.1-46.7)."""
        from tracehound.adapters.news_seeds import NewsSeedReader  # noqa: PLC0415  (it imports this module)

        return NewsSeedReader(tuple(urls), self)

    # -- discovery ---------------------------------------------------------

    def discover(self, profile: SourceProfile, window: Window, subject: Subject, settings: CollectSettings,
                 relevance: RelevanceSettings, adapter_settings: Mapping[str, Any], fetcher: Fetcher,  # noqa: ARG002
                 known: KnownDocuments) -> DiscoveryResult:
        """Candidates from the profile's own listings and site search. Requirements 15.1-15.11, 8.3, 8.7."""
        return _Discovery(profile, window, subject, settings, relevance, fetcher, known).run()

    # -- reading -----------------------------------------------------------

    def read(self, candidate: Candidate, profile: SourceProfile, window: Window,
             fetcher: Fetcher) -> ExtractedDocument | Unreadable:
        """Fetch and extract one story. Requirements 16.1-16.8, 10.5, 48.7.

        With the archive fallback on (the fetcher's settings), a page that could
        not be read directly for an eligible reason is read from its archived
        capture. Requirements 7.15, 48.2-48.10.
        """
        if fetcher.settings.archive_fallback:
            return read_with_fallback(candidate, profile, window, fetcher, fetcher.settings, self._read_page,
                                      markers=_profile_markers(profile))
        return self._read_page(candidate, profile, window, fetcher)

    def _read_page(self, candidate: Candidate, profile: SourceProfile, window: Window, fetcher: Fetcher,
                   fetched: FetchResult | None = None) -> ExtractedDocument | Unreadable:
        """Fetch and extract one page; extract ``fetched`` instead when it is given (an archived capture)."""
        markers = _profile_markers(profile)
        if fetched is not None:
            result = fetched
        else:
            result = fetcher.fetch(candidate.url, kind="page", host_interval=profile.access.min_interval_seconds,
                                   markers=markers)
        if result.outcome != "ok":
            return Unreadable(candidate, result.outcome, None if result.outcome == "robots" else result)
        extraction_table = profile.adapter_section.get("extraction", {}) or {}
        notes: list[str] = []
        extracted = extract_html(result, window, notes, markers=markers,
                                 favor_precision=bool(extraction_table.get("favor_precision", False)),
                                 drop_selectors=tuple(extraction_table.get("drop_selectors", ())))
        if isinstance(extracted, Unreadable):
            return Unreadable(candidate, extracted.reason)
        return self._document(candidate, profile, extracted, fetcher.settings.min_full_text_chars)

    @staticmethod
    def _document(candidate: Candidate, profile: SourceProfile, page: HtmlExtraction,
                  min_full_text_chars: int) -> ExtractedDocument:
        canonical = candidate.canonical_url
        if page.canonical_url and on_domains(page.canonical_url, profile.domains):
            canonical = canonicalise_url(page.canonical_url, profile)

        date_estimated = False
        date = page.date
        if date is None:
            fallback = candidate.listed_date or _url_date(candidate.url)
            if fallback is not None:
                date, date_estimated = fallback, True

        if page.title:
            headline, rebuilt = page.title, False
        else:
            headline, rebuilt = rebuild_headline(candidate.url), True

        text_sentences = split_sentences(page.text)
        summary = page.description or (text_sentences[0] if text_sentences else "")
        links = tuple(Link(link.href, link.anchor_text,
                           None if link.sentence_index is None else link.sentence_index + 1)
                      for link in page.links if not is_non_citation(link.href))
        partial = len(page.text) < min_full_text_chars or profile.access.status == "partial"
        return ExtractedDocument(
            id=doc_id(canonical), source=profile.key, profile=profile.key, url=candidate.url,
            canonical_url=canonical, external_ids=(), headline=headline, headline_rebuilt=rebuilt,
            summary=summary, authors=page.authors, venue=None, published_at=page.published_at,
            date=date.isoformat() if date is not None else None, date_estimated=date_estimated,
            type=document_type(candidate.url, profile), found_by=candidate.found_by, access=candidate.access,
            text=page.text, sentences=(headline, *text_sentences), links=links, references=(),
            text_status="partial" if partial else "full",
        )

    # -- sources, copies, citations -----------------------------------------

    def source_for(self, doc: ExtractedDocument, profile: SourceProfile) -> dict[str, Any]:  # noqa: ARG002
        """The outlet as a Source row."""
        return {"key": profile.key, "name": profile.name, "region": profile.region, "kind": profile.kind,
                "in_corpus": True, "access_status": profile.access.status, "access_note": profile.access.note}

    def dedup_rules(self) -> Sequence[Any]:
        return [media_rule]

    def find_citations(self, doc: ExtractedDocument, ctx: CitationContext) -> list[Citation]:
        """Links and credits in one story (Requirements 17.1-17.10).

        Every body link is a raw ``link`` citation whose evidence is the target
        URL. Each source name or alias the context's matcher finds in a
        sentence is a ``first_credit`` or ``credit`` when an attribution phrase
        from ``lexicons/news_attribution.toml`` surrounds it; the evidence is
        the phrase with the name as written, never anchor text.
        """
        out: list[Citation] = []
        for link in doc.links:
            href = link.href if isinstance(link, Link) else str(link)
            index = link.sentence_index if isinstance(link, Link) else None
            if is_non_citation(href):
                continue
            out.append(Citation(from_id=doc.id, to_document=None, to_source=None, kind="link", resolution="url",
                                evidence=href, sentence_indexes=() if index is None else (index,), href=href,
                                sentence_index=index))
        matcher = ctx.matcher
        if matcher is None:
            return out
        for i, sentence in enumerate(doc.sentences):
            for key, start, end in matcher.find(sentence):
                hit = attribution(sentence, start, end)
                if hit is not None:
                    kind, evidence = hit
                    out.append(Citation(from_id=doc.id, to_document=None, to_source=key, kind=kind,
                                        resolution="name", evidence=evidence, sentence_indexes=(i,),
                                        sentence_index=i))
        return out

    def cited_documents(self, citations: Sequence[Any], fetcher: Fetcher) -> list[CitedDocument]:  # noqa: ARG002
        """None: primary documents cited by news are created by the citation core."""
        return []

    def shipped_sources(self) -> tuple[CitedSourceName, ...]:
        """The wire services and agencies in ``lexicons/news_sources.toml``, for the source-name matcher."""
        return shipped_sources()


_SHARED_KEYS = frozenset({"key", "name", "adapter", "kind", "region", "domains", "aliases", "access"})


def document_type(url: str, profile: SourceProfile) -> str:
    """``primary`` for a press office; else the first ``[types]`` entry whose URL substring occurs in ``url``;
    ``story`` otherwise."""
    if profile.kind in PRIMARY_KINDS:
        return "primary"
    types = profile.adapter_section.get("types", {}) or {}
    for name, substrings in types.items():
        if name in _TYPE_NAMES and any(s and s in url for s in substrings):
            return name
    return "story"


# ---------------------------------------------------------------------------
# Citations: attribution phrases and shipped source names
# ---------------------------------------------------------------------------

NAME_SLOT = "{S}"


def _lexicon(name: str) -> dict[str, Any]:
    text = resources.files("tracehound.adapters").joinpath("lexicons", name).read_text(encoding="utf-8")
    return tomllib.loads(text)


def _words(text: str) -> str:
    return r"\s+".join(re.escape(w) for w in text.split())


@dataclass(frozen=True)
class AttributionPattern:
    """One attribution phrase around a source name, as regular expressions on either side of the name."""

    kind: str
    phrase: str
    before: re.Pattern[str] | None   # searched in the text before the name
    after: re.Pattern[str] | None    # matched at the text after the name

    @classmethod
    def build(cls, kind: str, phrase: str) -> AttributionPattern:
        prefix, suffix = phrase.split(NAME_SLOT, 1)
        before = after = None
        if prefix.strip():
            gap = r"\s*" if not prefix.rstrip()[-1].isalnum() else r"\s+"
            before = re.compile(r"(?<!\w)" + _words(prefix) + gap + r"$", re.IGNORECASE)
        if suffix.strip():
            gap = r"\s*" if not suffix.lstrip()[0].isalnum() else r"\s+"
            after = re.compile(gap + _words(suffix) + r"(?!\w)", re.IGNORECASE)
        return cls(kind, phrase, before, after)

    def evidence(self, name: str) -> str:
        return " ".join(self.phrase.replace(NAME_SLOT, name).split())


@functools.cache
def attribution_patterns() -> tuple[AttributionPattern, ...]:
    """``first_credit`` phrases, then ``credit`` phrases, each kind longest first."""
    data = _lexicon("news_attribution.toml")
    out: list[AttributionPattern] = []
    for kind in ("first_credit", "credit"):
        phrases = sorted((p for p in data.get(kind, []) if NAME_SLOT in p), key=lambda p: (-len(p), p))
        out.extend(AttributionPattern.build(kind, p) for p in phrases)
    return tuple(out)


def attribution(sentence: str, start: int, end: int) -> tuple[str, str] | None:
    """``(kind, evidence)`` for the first attribution phrase around ``sentence[start:end]``, or ``None``."""
    before, name, after = sentence[:start], sentence[start:end], sentence[end:]
    for pattern in attribution_patterns():
        if pattern.before is not None and not pattern.before.search(before):
            continue
        if pattern.after is not None and not pattern.after.match(after):
            continue
        return pattern.kind, pattern.evidence(name)
    return None


@functools.cache
def shipped_sources() -> tuple[CitedSourceName, ...]:
    """The source names the news adapter ships, from ``lexicons/news_sources.toml``."""
    entries = _lexicon("news_sources.toml").get("sources", [])
    return tuple(CitedSourceName(key=e["key"], name=e["name"], aliases=tuple(e.get("aliases", [])),
                                 domains=tuple(e.get("domains", [])), kind=e.get("kind", "news service"),
                                 region=e.get("region")) for e in entries)

# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


class _Discovery:
    def __init__(self, profile: SourceProfile, window: Window, subject: Subject, settings: CollectSettings,
                 relevance: RelevanceSettings, fetcher: Fetcher, known: KnownDocuments) -> None:
        self.profile = profile
        self.window = window
        self.subject = subject
        self.settings = settings
        self.relevance = relevance
        self.fetcher = fetcher
        self.known = known
        self.table: Mapping[str, Any] = profile.adapter_section.get("discovery", {}) or {}
        pattern = self.table.get("article_url_pattern")
        self.pattern = re.compile(pattern) if pattern else None
        self.result = DiscoveryResult()
        self.failures: list[FetchResult] = []
        self.seen: set[str] = set()
        self.listing_fetches = 0
        self.search_fetches = 0
        self.cap_noted = False
        self.search_cap_noted = False
        self.interval = profile.access.min_interval_seconds

    # -- caps --------------------------------------------------------------

    def _listing_allowed(self, report: MethodReport) -> bool:
        if self.listing_fetches >= self.settings.max_listing_pages_per_source:
            if not self.cap_noted:
                report.notes.append(LISTING_CAP_NOTE)
                self.cap_noted = True
            return False
        self.listing_fetches += 1
        return True

    def _search_allowed(self, report: MethodReport) -> bool:
        if self.search_fetches >= self.settings.max_search_pages_per_source:
            if not self.search_cap_noted:
                report.notes.append(SEARCH_CAP_NOTE)
                self.search_cap_noted = True
            return False
        if not self._listing_allowed(report):
            return False
        self.search_fetches += 1
        return True

    # -- entries -----------------------------------------------------------

    def _consider(self, entry: ListingEntry, method: str, report: MethodReport, access: str = "direct") -> bool:
        """Decide one entry; True when it is a new on-domain URL (a candidate or a counted skip)."""
        canonical = canonicalise_url(entry.url, self.profile)
        if canonical in self.seen or not on_domains(canonical, self.profile.domains):
            return False
        self.seen.add(canonical)
        report.entries_seen += 1
        result = self.result
        listed = to_local_date(entry.date, self.window.timezone) if entry.date is not None else None
        if listed is not None and not self.window.contains(listed):
            result.skipped_window += 1
            return True
        if canonical in self.known.canonical_urls and doc_id(canonical) not in self.known.retry_ids:
            result.skipped_known += 1
            return True
        if (self.relevance.listing_prefilter and method not in PREFILTER_EXEMPT
                and not mentions_subject(entry.title, self.subject, self.relevance.keywords_any)
                and not mentions_subject(_slug_text(canonical), self.subject, self.relevance.keywords_any)):
            result.skipped_prefilter += 1
            return True
        if len(result.candidates) >= self.settings.max_pages_per_source:
            result.skipped_cap += 1
            return True
        result.candidates.append(Candidate(
            source=self.profile.key, url=entry.url, canonical_url=canonical, listed_date=listed,
            listed_title=entry.title, method=method, listing_url=entry.listing_url, payload_path=None,
            found_by="search" if method == SEARCH_METHOD else "listing", access=access))
        report.candidates_added += 1
        return True

    def _entries(self, method: str, url: str, report: MethodReport) -> Iterator[ListingEntry]:
        common = {"can_fetch": lambda: self._listing_allowed(report), "host_interval": self.interval}
        if method == "news_sitemap":
            return read_news_sitemap(self.fetcher, url, self.settings, report, self.failures, **common)
        if method == "sitemap_index":
            return read_sitemap_index(self.fetcher, url, self.window, self.settings, report, self.failures,
                                      **common)
        if method == "rss":
            return read_rss(self.fetcher, url, self.settings, report, self.failures, **common)
        assert self.pattern is not None
        return read_html_listing(self.fetcher, url, self.pattern, self.settings, report, self.failures, **common)

    def _method_order(self) -> list[str]:
        order = [k for k in self.table if k in LISTING_METHODS and self.table[k]]
        if self.table.get(SEARCH_METHOD):
            order.append(SEARCH_METHOD)
        return order

    def _run_listing(self, method: str, report: MethodReport) -> None:
        urls = list(self.table[method])
        if method == "archive_pages":
            urls = [u for template in urls for u in expand_archive_template(template, self.window)]
        if method in HTML_METHODS and self.pattern is None:
            report.notes.append("no article_url_pattern; HTML listings not read")
            return
        for url in urls:
            for entry in self._entries(method, url, report):
                self._consider(entry, method, report)

    def _run_search(self, report: MethodReport) -> None:
        if self.pattern is None:
            report.notes.append("no article_url_pattern; site search not read")
            return
        for template in self.table[SEARCH_METHOD]:
            if not on_domains(template.replace("{query}", "q").replace("{page}", "1"), self.profile.domains):
                report.notes.append(f"{template}: not on the source's own domains; not read")
                continue
            current_term: str | None = None
            stopped = False
            for term, _page, url in expand_site_search(template, self.subject,
                                                       self.settings.max_search_pages_per_source):
                if term != current_term:
                    current_term, stopped = term, False
                if stopped:
                    continue
                if self.fetcher.disallowed(url):
                    report.notes.append(f"robots.txt disallows {url}; not requested")
                    stopped = True
                    continue
                added = 0
                for entry in read_html_listing(self.fetcher, url, self.pattern, self.settings, report,
                                               self.failures, can_fetch=lambda: self._search_allowed(report),
                                               host_interval=self.interval):
                    if self._consider(entry, SEARCH_METHOD, report):
                        added += 1
                if added == 0:
                    stopped = True

    def run(self) -> DiscoveryResult:
        for method in self._method_order():
            report = MethodReport(method)
            self.result.methods.append(report)
            if method == SEARCH_METHOD:
                self._run_search(report)
            else:
                self._run_listing(method, report)
        if self.settings.archive_fallback and any(fallback_applies(f, self.settings) for f in self.failures):
            report = MethodReport(WAYBACK_METHOD)
            self.result.methods.append(report)
            for entry in wayback_listing_entries(self.profile, self.failures, self.window, self.settings,
                                                 self.fetcher, report):
                self._consider(entry, WAYBACK_METHOD, report, access=ARCHIVED)
        self.result.candidates.sort(key=lambda c: (c.listed_date or datetime.date.max, c.canonical_url))
        self.result.listing_failures = list(self.failures)  # type: ignore[attr-defined]
        return self.result


__all__ = [
    "DOCUMENT_TYPES", "DOMAIN", "NEWS_KINDS", "AttributionPattern", "NewsAdapter", "attribution",
    "attribution_patterns", "document_type", "media_rule", "mentions_subject", "normalise_headline", "on_domains",
    "rebuild_headline", "shipped_sources",
]
