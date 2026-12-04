"""Automatic news source profiles for outlets that no profile in the run covers (Requirements 11.3-11.5).

``build_profile(domain, fetcher)`` reads, through the shared fetcher, the
domain's ``robots.txt`` and homepage, and returns a news profile (a TOML-ready
dict that passes the profile checks) or a refusal reason:

- ``robots``: robots.txt disallows ``/`` for tracehound, or cannot be read.
- ``ai_reservation``: a comment block in robots.txt reserves AI or
  machine-learning use (see ``reserves_ai_use``), ``/ai.txt`` disallows ``/``
  for every agent, or ``/.well-known/tdmrep.json`` declares
  ``tdm-reservation: 1``.
- ``no_listing``: no listing was found.

Listings come from three places, and each one is kept only when robots.txt
allows it for tracehound: every ``Sitemap:`` line of robots.txt (a path that
contains ``news`` is a news sitemap, any other a sitemap index); RSS and Atom
``<link rel="alternate">`` feeds on the homepage, on the domain or one of its
subdomains; and ``/news-sitemap.xml`` and ``/sitemap_news.xml`` when they
answer with XML.

The fetched texts are data: they are parsed, never followed as instructions.
Profiles hold no rate-limit numbers.

``linked_domains`` lists the outlets the run's documents link to that no
profile covers, without the hosts in ``DENYLIST`` (social networks, video
sites, search engines, shared content-delivery hosts) and without subdomains
of profile domains that start with a CDN-like label (``CDN_LABELS``).
``is_primary_domain`` marks the domains that are primary sources (government,
military and investor-relations sites, and ``[primary] domains``): the
collection driver builds no profile for them.
"""

from __future__ import annotations

import json
import re
import urllib.robotparser
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

REFUSE_ROBOTS = "robots"
REFUSE_AI = "ai_reservation"
REFUSE_NO_LISTING = "no_listing"
AUTO_KIND = "newspaper"
AUTO_DOMAIN = "news"   # automatic profiles are built only for runs of the adapter with this domain
NEWS_SITEMAP_PATHS = ("/news-sitemap.xml", "/sitemap_news.xml")
FEED_TYPES = ("application/rss+xml", "application/atom+xml")
KEY_MAX = 32

# Hosts that are not news outlets. A host matches an entry when it equals it or is a subdomain of it.
DENYLIST: tuple[str, ...] = (
    # social networks and messaging
    "facebook.com", "fb.com", "fb.me", "instagram.com", "twitter.com", "x.com", "t.co", "linkedin.com",
    "lnkd.in", "tiktok.com", "reddit.com", "threads.net", "bsky.app", "mastodon.social", "pinterest.com",
    "tumblr.com", "snapchat.com", "t.me", "telegram.org", "whatsapp.com", "wa.me", "discord.com", "discord.gg",
    # video and audio
    "youtube.com", "youtu.be", "vimeo.com", "dailymotion.com", "twitch.tv", "soundcloud.com", "spotify.com",
    "podcasts.apple.com",
    # search engines
    "google.com", "bing.com", "duckduckgo.com", "yahoo.com", "baidu.com", "yandex.com", "yandex.ru",
    "ecosia.org", "search.brave.com",
    # shared content-delivery and asset hosts
    "cloudfront.net", "akamaihd.net", "akamaized.net", "fastly.net", "cloudflare.com", "googleapis.com",
    "gstatic.com", "googleusercontent.com", "amazonaws.com", "wp.com", "gravatar.com", "doubleclick.net",
)
# First host labels that mark an asset host; such a host is skipped when it is a subdomain of a profile domain
# or of the linking document's own host (the outlet's own CDN).
CDN_LABELS = frozenset({"cdn", "static", "img", "images", "image", "assets", "media", "fonts", "js", "css",
                        "i", "s", "pix", "photos"})

_AI_WORDS = re.compile(r"\b(ai|artificial intelligence|machine learning|llms?|large language models?|"
                       r"(?:model )?training|text and data mining|tdm)\b", re.IGNORECASE)
_RESERVE_WORDS = re.compile(r"not permitted|prohibited|disallow\w*|may not|reserve[sd]?|not allowed|forbidden",
                            re.IGNORECASE)
_SEPARATORS = re.compile(r"\s+[|\-\u2013\u2014:]\s+")
_GENERIC_TITLES = frozenset({"home", "homepage", "home page", "news", "latest news", "breaking news", "front page",
                             "welcome", "index"})
_LABEL_PREFIXES = ("www.", "m.", "amp.")


@dataclass(frozen=True)
class AutoProfileResult:
    """A built profile, or the reason none was built. ``detail`` says which rule or file decided it."""

    domain: str
    key: str
    profile: dict[str, Any] | None
    reason: str | None = None
    detail: str = ""

    @property
    def accepted(self) -> bool:
        return self.profile is not None


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def normal_domain(domain: str) -> str:
    """Lower case, no trailing dot, no leading ``www.``."""
    host = domain.strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") and "." in host[4:] else host


def profile_key(domain: str) -> str:
    """The key for a domain: lower case without ``www.``, every other character than a-z and 0-9 as ``_``."""
    key = re.sub(r"[^a-z0-9]", "_", normal_domain(domain))[:KEY_MAX].strip("_")
    return key if len(key) >= 2 else (key + "__")[:2]


def _host(url: str) -> str | None:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    return host.lower().rstrip(".") if host else None


def _bare(host: str) -> str:
    for prefix in _LABEL_PREFIXES:
        if host.startswith(prefix) and "." in host[len(prefix):]:
            return host[len(prefix):]
    return host


def _within(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def same_site(host: str, domain: str) -> bool:
    """True when ``host`` is ``domain``, its ``www.`` form or one of its subdomains."""
    return _within(_bare(host), normal_domain(domain))


# ---------------------------------------------------------------------------
# robots.txt, ai.txt and tdmrep.json
# ---------------------------------------------------------------------------


def _comment_blocks(text: str) -> list[str]:
    """Runs of consecutive comment lines, each joined into one text."""
    blocks: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        comment = stripped.split("#", 1)[1] if "#" in stripped else None
        if comment is not None and stripped.startswith("#"):
            current.append(comment.strip())
            continue
        if current:
            blocks.append(" ".join(current))
            current = []
        if comment is not None:           # a comment after a rule stands alone
            blocks.append(comment.strip())
    if current:
        blocks.append(" ".join(current))
    return blocks


def reserves_ai_use(robots_text: str) -> str | None:
    """The first robots.txt comment block that names AI or machine-learning use together with a reservation.

    A block is a run of consecutive comment lines. It reserves AI use when it
    contains, case-insensitively, one of AI, artificial intelligence,
    machine learning, LLM, large language model, training, text and data
    mining or TDM, and one of not permitted, prohibited, disallow, may not,
    reserve(s/d), not allowed or forbidden.
    """
    for block in _comment_blocks(robots_text):
        if _AI_WORDS.search(block) and _RESERVE_WORDS.search(block):
            return block
    return None


def _sitemap_lines(robots_text: str) -> list[str]:
    out: list[str] = []
    for line in robots_text.splitlines():
        name, _, value = line.split("#", 1)[0].partition(":")
        if name.strip().lower() == "sitemap" and value.strip():
            url = value.strip()
            if urlsplit(url).scheme.lower() in ("http", "https") and url not in out:
                out.append(url)
    return out


def _text(result: Any) -> str | None:
    if getattr(result, "outcome", None) != "ok" or result.body is None:
        return None
    return result.body.decode("utf-8", errors="replace")


def _ai_txt_disallows(text: str, domain: str) -> bool:
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(text.splitlines())
    return not parser.can_fetch("*", f"https://{domain}/")


def _tdm_reserved(text: str) -> bool:
    try:
        data = json.loads(text)
    except ValueError:
        return False
    entries = data if isinstance(data, list) else [data]
    for entry in entries:
        if isinstance(entry, Mapping) and str(entry.get("tdm-reservation", "")).strip() == "1":
            return True
    return False


# ---------------------------------------------------------------------------
# The homepage
# ---------------------------------------------------------------------------


class _HomeParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.site_name: str | None = None
        self.title_parts: list[str] = []
        self.in_title = False
        self.title_done = False
        self.feeds: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta" and self.site_name is None:
            if (a.get("property") or a.get("name") or "").strip().lower() == "og:site_name" and a.get("content", "").strip():
                self.site_name = " ".join(a["content"].split())
        elif tag == "link":
            rels = (a.get("rel") or "").lower().split()
            kind = (a.get("type") or "").strip().lower()
            if "alternate" in rels and kind in FEED_TYPES and a.get("href", "").strip():
                self.feeds.append(a["href"].strip())
        elif tag == "title" and not self.title_done:
            self.in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self.in_title:
            self.in_title = False
            self.title_done = True

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)


def _parse_home(text: str) -> _HomeParser:
    parser = _HomeParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception:  # noqa: BLE001  (malformed markup keeps whatever was read)
        pass
    return parser


def site_name(title: str, domain: str) -> str:
    """A site name from a page title: the part between `` | ``, `` - ``, `` – ``, `` — `` or `` : `` separators
    that resembles the domain, else the first part that is not a generic word such as ``Home``."""
    title = " ".join(title.split())
    parts = [p.strip() for p in _SEPARATORS.split(title) if p.strip()]
    if not parts:
        return ""
    label = re.sub(r"[^a-z0-9]", "", normal_domain(domain).split(".")[0])
    for part in parts:
        squashed = re.sub(r"[^a-z0-9]", "", part.lower())
        if squashed and label and (squashed in label or label in squashed):
            return part
    for part in parts:
        if part.lower() not in _GENERIC_TITLES:
            return part
    return parts[0]


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------


def _is_xml(result: Any) -> bool:
    if getattr(result, "outcome", None) != "ok" or result.body is None:
        return False
    head = result.body.lstrip(b"\xef\xbb\xbf \t\r\n")[:200].lower()
    if head.startswith((b"<?xml", b"<urlset", b"<sitemapindex")):
        return True
    kind = (result.content_type or "").lower()
    return "xml" in kind and not head.startswith((b"<!doctype html", b"<html"))


def build_profile(domain: str, fetcher: Any) -> AutoProfileResult:
    """A news profile for ``domain`` from its robots.txt and homepage, or a refusal; see the module docstring."""
    domain = normal_domain(domain)
    key = profile_key(domain)
    base = f"https://{domain}"
    home = f"{base}/"

    def refuse(reason: str, detail: str) -> AutoProfileResult:
        return AutoProfileResult(domain, key, None, reason, detail)

    if fetcher.disallowed(home):
        return refuse(REFUSE_ROBOTS, "robots.txt disallows / for tracehound or could not be read")
    robots_text = _text(fetcher.fetch(f"{base}/robots.txt", kind="robots")) or ""
    block = reserves_ai_use(robots_text)
    if block is not None:
        return refuse(REFUSE_AI, f"robots.txt comment reserves AI use: {block[:200]}")
    ai_text = _text(fetcher.fetch(f"{base}/ai.txt", kind="page"))
    if ai_text is not None and _ai_txt_disallows(ai_text, domain):
        return refuse(REFUSE_AI, "ai.txt disallows / for every agent")
    tdm_text = _text(fetcher.fetch(f"{base}/.well-known/tdmrep.json", kind="page"))
    if tdm_text is not None and _tdm_reserved(tdm_text):
        return refuse(REFUSE_AI, "tdmrep.json declares tdm-reservation 1")

    news_sitemaps: list[str] = []
    sitemap_index: list[str] = []
    rss: list[str] = []

    def keep(url: str, into: list[str]) -> None:
        if url not in news_sitemaps and url not in sitemap_index and url not in rss and not fetcher.disallowed(url):
            into.append(url)

    for url in _sitemap_lines(robots_text):
        path = urlsplit(url).path.lower()
        keep(url, news_sitemaps if "news" in path else sitemap_index)

    home_result = fetcher.fetch(home, kind="page")
    home_text = _text(home_result)
    parsed = _parse_home(home_text) if home_text is not None else _HomeParser()
    page_url = getattr(home_result, "final_url", None) or home
    for href in parsed.feeds:
        url = urljoin(page_url, href)
        host = _host(url)
        if host is not None and urlsplit(url).scheme.lower() in ("http", "https") and same_site(host, domain):
            keep(url, rss)

    for path in NEWS_SITEMAP_PATHS:
        url = base + path
        if url in news_sitemaps or url in sitemap_index or fetcher.disallowed(url):
            continue
        if _is_xml(fetcher.fetch(url, kind="listing")):
            keep(url, news_sitemaps)

    if not (news_sitemaps or sitemap_index or rss):
        return refuse(REFUSE_NO_LISTING, "no sitemap, feed or news sitemap allowed by robots.txt was found")

    name = parsed.site_name or site_name("".join(parsed.title_parts), domain) or domain
    discovery: dict[str, list[str]] = {}
    if news_sitemaps:
        discovery["news_sitemap"] = news_sitemaps
    if sitemap_index:
        discovery["sitemap_index"] = sitemap_index
    if rss:
        discovery["rss"] = rss
    profile: dict[str, Any] = {
        "key": key, "name": name, "adapter": "news", "kind": AUTO_KIND,
        "domains": [domain, f"www.{domain}"], "aliases": [name] if name != domain else [],
        "discovery": discovery,
        "access": {"status": "open", "note": (
            "Built automatically from robots.txt and the homepage: listings come from robots.txt Sitemap lines, "
            "homepage feed links and the news sitemap paths, each allowed by robots.txt for tracehound. "
            "Region, kind and access have not been checked by hand.")},
    }
    return AutoProfileResult(domain, key, profile, None, "")


def profile_toml(profile: Mapping[str, Any]) -> str:
    """TOML text for a profile made of strings, lists of strings and one level of tables."""

    def value(v: Any) -> str:
        if isinstance(v, str):
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (list, tuple)):
            return "[" + ", ".join(value(x) for x in v) + "]"
        raise TypeError(f"cannot write {type(v).__name__} to a profile")

    lines = [f"{k} = {value(v)}" for k, v in profile.items() if not isinstance(v, Mapping)]
    for name, table in profile.items():
        if isinstance(table, Mapping):
            lines += ["", f"[{name}]"] + [f"{k} = {value(v)}" for k, v in table.items()]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Choosing domains
# ---------------------------------------------------------------------------


def covered(host: str, domains: Iterable[str]) -> bool:
    """True when ``host`` is one of ``domains`` (ignoring a leading www., m. or amp.) or a subdomain of one."""
    bare = _bare(host)
    return any(_within(bare, _bare(d.strip().lower().rstrip("."))) or _within(host, d.strip().lower().rstrip("."))
               for d in domains if d.strip())


def denied(host: str) -> bool:
    """True for a host in ``DENYLIST`` or a subdomain of one, and for hosts that are not domain names."""
    if "." not in host or re.fullmatch(r"[0-9.]+|\[?[0-9a-f:]+\]?", host):
        return True
    return any(_within(host, d) for d in DENYLIST)


def _asset_host(host: str, owners: Iterable[str]) -> bool:
    first, _, rest = host.partition(".")
    return first in CDN_LABELS and any(_within(rest, normal_domain(o)) or _within(host, normal_domain(o))
                                       for o in owners)


PRIMARY_SUFFIXES = (".gov", ".mil")
PRIMARY_SUBDOMAIN_LABELS = frozenset({"ir", "investor", "investors"})
_GOV_COUNTRY = re.compile(r"(?:^|\.)gov\.[a-z]{2}$")


def is_primary_domain(domain: str, primary_domains: Iterable[str] = ()) -> bool:
    """True when ``domain`` is a primary source rather than a news outlet (Requirement 11.3).

    A domain is primary when, ignoring case, a trailing dot and a leading
    ``www.``:

    - it ends in ``.gov`` or ``.mil``, or is or ends in ``gov.`` followed by
      a two-letter country code (``gov.uk``, ``hmrc.gov.uk``);
    - it is a subdomain whose first label is ``ir``, ``investor`` or
      ``investors`` (``ir.example.com``; the bare ``ir.com`` is not);
    - it equals an entry of ``primary_domains`` (the run's ``[primary]
      domains``) or is a subdomain of one.

    No automatic profile is built for a primary domain and its listings are
    not read; pages linked on it are primary documents.
    """
    host = normal_domain(domain)
    if not host or "." not in host:
        return False
    if host.endswith(PRIMARY_SUFFIXES) or _GOV_COUNTRY.search(host):
        return True
    labels = host.split(".")
    if len(labels) >= 3 and labels[0] in PRIMARY_SUBDOMAIN_LABELS:
        return True
    return any(_within(host, normal_domain(d)) for d in primary_domains if d and d.strip())


def linked_domains(documents: Iterable[tuple[str, Sequence[str]]], profile_domains: Iterable[str],
                   skip: Iterable[str] = ()) -> list[tuple[str, int]]:
    """``(domain, number of documents linking to it)`` for linked outlets no profile covers, most linked first,
    then by name. ``documents`` holds each document's own URL with its outbound link URLs; ``skip`` holds more
    domains to leave out."""
    domains = [d for d in profile_domains if d]
    skipped = {normal_domain(s) for s in skip}
    counts: dict[str, int] = {}
    for own_url, links in documents:
        own = _host(own_url) or ""
        seen: set[str] = set()
        for href in links:
            if urlsplit(href).scheme.lower() not in ("http", "https"):
                continue
            host = _host(href)
            if not host or denied(host) or covered(host, domains) or _asset_host(host, [*domains, own]):
                continue
            if own and same_site(host, normal_domain(own)):
                continue
            domain = normal_domain(host)
            if domain in skipped or domain in seen:
                continue
            seen.add(domain)
            counts[domain] = counts.get(domain, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


__all__ = ["AUTO_DOMAIN", "AutoProfileResult", "CDN_LABELS", "DENYLIST", "REFUSE_AI", "REFUSE_NO_LISTING", "REFUSE_ROBOTS",
           "build_profile", "covered", "denied", "is_primary_domain", "linked_domains", "normal_domain", "profile_key", "profile_toml",
           "reserves_ai_use", "same_site", "site_name"]
