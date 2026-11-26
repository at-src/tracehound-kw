"""HTML extraction with trafilatura: text, links and page metadata (Requirements 16.1-16.8, 48.7).

The page body is decoded and parsed with lxml; ``<script>``, ``<style>``,
``<noscript>`` and ``<template>`` elements are removed before anything else
reads the page, and nothing from the page is ever executed. trafilatura then
gives the metadata (title, description, authors as printed, date, canonical
URL) and the main text as XML, from which the text blocks and the body links
are read. Page metadata dates are read from ``<meta>`` and ``<time>``
elements; a date is never guessed from the URL or the text here.
"""

from __future__ import annotations

import copy
import datetime
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

import trafilatura
from lxml import etree
from lxml import html as lxml_html

from tracehound.adapters.base import Unreadable
from tracehound.analyse.sentences import split_sentences
from tracehound.collect.fetch import AccessMarkers
from tracehound.collect.listings import parse_date, to_local_date, xml_parser
from tracehound.collect.records import Link

if TYPE_CHECKING:
    from tracehound.collect.fetch import FetchResult
    from tracehound.config import Window

_STRIPPED_TAGS = ("script", "style", "noscript", "template")
_BLOCK_TAGS = frozenset({"p", "head", "item", "quote", "cell", "list", "table", "row"})
_LEAF_BLOCKS = frozenset({"p", "head", "item", "quote", "cell"})
_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_\-]+)""", re.IGNORECASE)
_DATE_META = (
    ("property", "article:published_time"), ("property", "og:published_time"),
    ("name", "article:published_time"), ("itemprop", "datePublished"), ("name", "pubdate"),
    ("name", "publish-date"), ("name", "publication_date"), ("name", "date"), ("name", "dc.date"),
    ("name", "dcterms.date"), ("name", "sailthru.date"),
)
_SIMPLE_SELECTOR = re.compile(r"^([A-Za-z][A-Za-z0-9-]*)?(?:([.#])([A-Za-z0-9_-]+))?$")


@dataclass(frozen=True)
class HtmlExtraction:
    """What one HTML page gives.

    ``links`` carry the index of the sentence they sit in within
    ``split_sentences(text)`` (0-based), or None when it cannot be found.
    """

    title: str | None
    description: str | None
    authors: tuple[str, ...]
    published_at: str | None           # ISO 8601 UTC, when the page gives a time
    date: datetime.date | None         # in the window's time zone, from page metadata
    canonical_url: str | None
    text: str
    links: tuple[Link, ...]
    access_markers: tuple[str, ...]


def _charset(fetched: FetchResult, body: bytes) -> str:
    content_type = fetched.content_type or ""
    match = re.search(r"charset\s*=\s*\"?([A-Za-z0-9_\-]+)", content_type, re.IGNORECASE)
    if match:
        return match.group(1)
    meta = _CHARSET.search(body[:4096])
    return meta.group(1).decode("ascii") if meta else "utf-8"


def _parse(body: bytes, charset: str) -> Any | None:
    try:
        parser = lxml_html.HTMLParser(encoding=charset, no_network=True, remove_comments=True)
    except LookupError:
        parser = lxml_html.HTMLParser(encoding="utf-8", no_network=True, remove_comments=True)
    try:
        return lxml_html.fromstring(body, parser=parser)
    except (etree.ParserError, etree.XMLSyntaxError, ValueError, LookupError):
        return None


def selector_xpath(selector: str) -> str | None:
    """XPath for a simple CSS selector (``tag``, ``.class``, ``#id``, ``tag.class``, ``tag#id``); None otherwise."""
    match = _SIMPLE_SELECTOR.fullmatch(selector.strip())
    if not match or not (match.group(1) or match.group(2)):
        return None
    tag, sign, name = match.group(1) or "*", match.group(2), match.group(3)
    if sign == ".":
        return f"//{tag}[contains(concat(' ', normalize-space(@class), ' '), ' {name} ')]"
    if sign == "#":
        return f"//{tag}[@id='{name}']"
    return f"//{tag}"


def _strip(tree: Any, drop_selectors: Sequence[str], notes: list[str]) -> None:
    for element in tree.xpath("|".join(f"//{t}" for t in _STRIPPED_TAGS)):
        element.drop_tree()
    for selector in drop_selectors:
        xpath = selector_xpath(selector)
        if xpath is None:
            notes.append(f"extraction.drop_selectors: {selector!r} is not a supported selector; ignored")
            continue
        for element in tree.xpath(xpath):
            if element.getparent() is not None:
                element.drop_tree()


def _meta_date(tree: Any) -> datetime.date | None:
    for attribute, value in _DATE_META:
        for node in tree.xpath(f"//meta[translate(@{attribute}, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
                               f"'abcdefghijklmnopqrstuvwxyz')='{value.lower()}']"):
            parsed = parse_date(node.get("content"))
            if parsed is not None:
                return parsed
    for node in tree.xpath("//time[@datetime]"):
        parsed = parse_date(node.get("datetime"))
        if parsed is not None:
            return parsed
    return None


def _markers(text: str, markers: AccessMarkers | None) -> tuple[str, ...]:
    if markers is None:
        return ()
    folded = text.lower()
    found = [m for m in (*markers.paywall, *markers.login, *markers.bot_check) if m and m.lower() in folded]
    return tuple(dict.fromkeys(found))


def _leaf_blocks(main: Any) -> list[Any]:
    out = []
    for node in main.iter():
        if not isinstance(node.tag, str) or node.tag not in _LEAF_BLOCKS:
            continue
        if any(isinstance(d.tag, str) and d.tag in _BLOCK_TAGS for d in node.iterdescendants()):
            continue
        out.append(node)
    return out


def _norm(text: str) -> str:
    return " ".join(text.split())


def _text_and_links(xml: str, base: str) -> tuple[str, tuple[Link, ...]]:
    try:
        root = etree.fromstring(xml.encode("utf-8"), xml_parser())
    except (etree.XMLSyntaxError, ValueError):
        return "", ()
    main = root.find("main")
    if main is None:
        return "", ()
    lines: list[str] = []
    links: list[Link] = []
    offset = 0
    for block in _leaf_blocks(main):
        line = _norm("".join(block.itertext()))
        if not line:
            continue
        sentences = split_sentences(line)
        spans: list[tuple[int, int]] = []
        cursor = 0
        for sentence in sentences:
            at = line.find(sentence, cursor)
            at = cursor if at < 0 else at
            spans.append((at, at + len(sentence)))
            cursor = at + len(sentence)
        cursor = 0
        for ref in block.iter("ref"):
            href = (ref.get("target") or "").strip()
            if not href:
                continue
            absolute = urljoin(base, href)
            if urlsplit(absolute).scheme.lower() not in ("http", "https"):
                continue
            anchor = _norm("".join(ref.itertext()))
            index: int | None = None
            if anchor:
                at = line.find(anchor, cursor)
                if at >= 0:
                    cursor = at + len(anchor)
                    for i, (begin, end) in enumerate(spans):
                        if begin <= at < end:
                            index = offset + i
                            break
            links.append(Link(href=absolute, anchor_text=anchor, sentence_index=index))
        lines.append(line)
        offset += len(sentences)
    return "\n".join(lines), tuple(links)


def _authors(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(dict.fromkeys(a.strip() for a in value.split(";") if a.strip()))


def _iso_utc(value: datetime.datetime) -> str:
    aware = value if value.tzinfo is not None else value.replace(tzinfo=datetime.timezone.utc)
    return aware.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def extract_html(fetched: FetchResult, window: Window, notes: list[str], *,
                 markers: AccessMarkers | None = None, favor_precision: bool = False,
                 drop_selectors: Sequence[str] = ()) -> HtmlExtraction | Unreadable:
    """Extract one fetched HTML page; ``Unreadable(None, "empty_text")`` when it has no main text.

    ``notes`` receives notes about the extraction (ignored selectors, access
    markers found in the body). Requirements 16.1-16.8, 48.7.
    """
    body = fetched.body or b""
    tree = _parse(body, _charset(fetched, body)) if body.strip() else None
    if tree is None:
        return Unreadable(None, "empty_text")
    _strip(tree, drop_selectors, notes)
    base = fetched.final_url or fetched.url

    found = _markers(tree.text_content(), markers)
    for marker in found:
        notes.append(f"access marker {marker!r} found in the page body")

    try:
        meta = trafilatura.bare_extraction(copy.deepcopy(tree), with_metadata=True, include_links=False,
                                           favor_precision=favor_precision, include_comments=False,
                                           date_extraction_params={"extensive_search": False,
                                                                   "original_date": True})
        xml = trafilatura.extract(copy.deepcopy(tree), url=base, output_format="xml", include_links=True,
                                  favor_precision=favor_precision, include_comments=False,
                                  with_metadata=False)
    except Exception as exc:  # trafilatura failures on hostile input are recorded, never fatal
        notes.append(f"extraction failed: {type(exc).__name__}")
        return Unreadable(None, "empty_text")

    text, links = _text_and_links(xml, base) if xml else ("", ())
    if not text.strip() and meta is not None:
        text = "\n".join(_norm(line) for line in (getattr(meta, "text", None) or "").splitlines() if line.strip())
        links = ()
    if not text.strip():
        return Unreadable(None, "empty_text")

    raw_date = _meta_date(tree)
    if raw_date is None and meta is not None and getattr(meta, "date", None):
        raw_date = parse_date(meta.date)
    published_at = _iso_utc(raw_date) if isinstance(raw_date, datetime.datetime) else None
    date = to_local_date(raw_date, window.timezone) if raw_date is not None else None

    canonical = None
    for node in tree.xpath("//link[@rel='canonical'][@href]"):
        canonical = urljoin(base, node.get("href").strip())
        break
    title = getattr(meta, "title", None) if meta is not None else None
    description = getattr(meta, "description", None) if meta is not None else None
    return HtmlExtraction(
        title=_norm(title) or None if title else None,
        description=_norm(description) or None if description else None,
        authors=_authors(getattr(meta, "author", None) if meta is not None else None),
        published_at=published_at,
        date=date,
        canonical_url=canonical,
        text=text,
        links=links,
        access_markers=found,
    )


__all__ = ["HtmlExtraction", "extract_html", "selector_xpath"]
