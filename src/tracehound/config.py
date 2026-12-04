"""Run configuration: subject, window, adapter, sources and stage settings.

``load_run_config`` reads ``run.toml`` with ``tomllib`` and checks every rule of
the run configuration. The first invalid value raises ``UsageError`` naming the
field; nothing is written before the whole file has passed. ``write_run_config``
writes the file from template text, so no TOML writer is needed.
"""

from __future__ import annotations

import csv
import datetime
import functools
import importlib.util
import io
import math
import os
import re
import tomllib
import zoneinfo
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from tracehound.errors import UsageError

DEFAULT_PROJECT_URL = "https://github.com/at-src/tracehound-kw"
DEFAULT_SOURCES_DIR = Path("sources")   # the profiles folder when --sources-dir is not given

# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Subject:
    name: str
    aliases: tuple[str, ...] = ()

    def patterns(self) -> list[re.Pattern[str]]:
        """One word-bounded, case-insensitive pattern per name and alias, longest first."""
        return [re.compile(_phrase_regex(term), re.IGNORECASE) for term in _terms_longest_first(self)]


def count_mentions(text: str, subject: Subject) -> int:
    """Count word-bounded, case-insensitive mentions of the subject's name and aliases.

    A span matched by more than one name or alias counts once; the longest match wins.
    """
    if not text:
        return 0
    return sum(1 for _ in _combined_pattern(subject.name, subject.aliases).finditer(text))


def _phrase_regex(term: str) -> str:
    """A plain phrase as a regex: escaped, any whitespace run between words, word-bounded at both ends."""
    words = term.split()
    body = r"\s+".join(re.escape(w) for w in words)
    return rf"(?<!\w){body}(?!\w)"


def _terms_longest_first(subject: Subject) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for term in (subject.name, *subject.aliases):
        key = " ".join(term.split()).casefold()
        if key and key not in seen:
            seen.add(key)
            terms.append(term)
    return sorted(terms, key=lambda t: (-len(" ".join(t.split())), t))


@functools.lru_cache(maxsize=64)
def _combined_pattern(name: str, aliases: tuple[str, ...]) -> re.Pattern[str]:
    # Longest alternatives first, so at any position the longest name or alias matches.
    terms = _terms_longest_first(Subject(name, aliases))
    return re.compile("|".join(f"(?:{_phrase_regex(t)})" for t in terms), re.IGNORECASE)


@dataclass(frozen=True)
class Window:
    start: datetime.date
    end: datetime.date
    timezone: str = "UTC"
    event: datetime.date | None = None

    def contains(self, d: datetime.date) -> bool:
        return self.start <= d <= self.end

    def side(self, d: datetime.date | None) -> Literal["before", "after", "undated"] | None:
        """None when no event date is set; 'after' includes the event day itself."""
        if self.event is None:
            return None
        if d is None:
            return "undated"
        return "before" if d < self.event else "after"


@dataclass(frozen=True)
class CollectSettings:
    max_pages_per_source: int = 500
    max_listing_pages_per_source: int = 200
    max_response_bytes: int = 5_000_000
    max_listing_bytes: int = 20_000_000
    max_redirects: int = 5
    max_sitemap_depth: int = 2
    timeout_seconds: float = 20.0
    default_min_interval_seconds: float = 2.0
    max_retries: int = 3
    max_hosts_in_parallel: int = 4
    min_full_text_chars: int = 600
    archive_fallback: bool = False
    max_search_pages_per_source: int = 20
    max_archive_requests_per_source: int = 200
    archive_min_interval_seconds: float = 5.0
    # The longest wait tracehound accepts when a server asks it to slow down (429 or 503 with Retry-After).
    # A longer wait stops the source and records the rest as not read, so the user decides whether to go on.
    max_wait_seconds: float = 300.0
    # News runs: the most outlets that collect builds automatic source profiles for in one generation.
    max_auto_profiles: int = 20


@dataclass(frozen=True)
class SeedSettings:
    urls: tuple[str, ...] = ()
    follow_depth: int = 2
    max_links_per_document: int = 30
    max_upstream_pages: int = 100


@dataclass(frozen=True)
class LinkListSettings:
    path: Path | None = None
    add_missing: bool = False


@dataclass(frozen=True)
class StatementSpec:
    key: str
    label: str
    date: datetime.date
    primary_url: str | None = None
    patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReportSettings:
    max_findings: int = 6
    findings_rules: Path | None = None
    min_n: int = 10
    summary_words: int = 60   # words of a summary shown on report pages, cut by trim_words


@dataclass(frozen=True)
class RelevanceSettings:
    min_mentions: int = 1
    headline_counts_double: bool = True
    keywords_any: tuple[str, ...] = ()
    listing_prefilter: bool = True


@dataclass(frozen=True)
class PrimarySettings:
    domains: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class CitedSourceName:
    key: str
    name: str
    aliases: tuple[str, ...]
    domains: tuple[str, ...]
    kind: str
    region: str | None = None



@dataclass(frozen=True)
class LanguageSettings:
    loaded_words: tuple[str, ...] = ()   # added to the shipped loaded-word list


@dataclass(frozen=True)
class HttpProviderSettings:
    base_url: str
    model: str
    api_key_env: str | None = "TRACEHOUND_API_KEY"
    paid: bool = True
    temperature: float = 0.0


@dataclass(frozen=True)
class ModelSettings:
    provider: Literal["agent", "http", "fake"] = "agent"
    tone_batch_size: int = 50
    claim_groups_per_call: int = 20
    samples_per_group: int = 5
    http: HttpProviderSettings | None = None


@dataclass(frozen=True)
class ClaimsSettings:
    merge: bool = True   # after naming, ask the model once which claims state the same thing


@dataclass(frozen=True)
class SourcesSettings:
    """The [sources] table: which profiles the run collects, and the folder they are read from."""

    include: tuple[str, ...]   # source profile keys
    dir: Path                  # absolute path of the profiles folder, recorded by init; a relative value
                               # in a TOML file is resolved against the folder holding that file


@dataclass(frozen=True)
class RunConfig:
    name: str
    adapter: str
    topic: str
    subject: Subject
    window: Window
    sources: SourcesSettings
    collect: CollectSettings = field(default_factory=CollectSettings)
    relevance: RelevanceSettings = field(default_factory=RelevanceSettings)
    primary: PrimarySettings = field(default_factory=PrimarySettings)
    cited_sources: tuple[CitedSourceName, ...] = ()
    language: LanguageSettings = field(default_factory=LanguageSettings)
    model: ModelSettings = field(default_factory=ModelSettings)
    seeds: SeedSettings = field(default_factory=SeedSettings)
    link_list: LinkListSettings = field(default_factory=LinkListSettings)
    statements: tuple[StatementSpec, ...] = ()
    report: ReportSettings = field(default_factory=ReportSettings)
    claims: ClaimsSettings = field(default_factory=ClaimsSettings)
    adapter_settings: Mapping[str, Any] = field(default_factory=dict)
    project_url: str = DEFAULT_PROJECT_URL


# ---------------------------------------------------------------------------
# Adapter lookup
# ---------------------------------------------------------------------------

# Returns the adapter registered under a name, or None when there is none. The
# returned object provides ``check_settings(raw) -> list[str]`` and may carry a
# ``domain`` attribute ("news", "papers").
AdapterLookup = Callable[[str], Any]


def default_adapter_lookup(name: str) -> Any:
    """Look the adapter up in ``tracehound.adapters.base``; None when it is not registered."""
    if importlib.util.find_spec("tracehound.adapters.base") is None:
        return None
    from tracehound.adapters import base  # noqa: PLC0415

    try:
        return base.get_adapter(name)
    except KeyError:
        return None


def _registered_names(lookup: AdapterLookup) -> list[str] | None:
    """The registered adapter names behind a lookup, or None when the lookup cannot list them.

    The default lookup lists the adapter registry; a lookup that is a mapping's
    ``get`` lists the mapping's keys.
    """
    if lookup is default_adapter_lookup:
        if importlib.util.find_spec("tracehound.adapters.base") is None:
            return []
        from tracehound.adapters import base  # noqa: PLC0415

        return base.adapter_names()
    owner = getattr(lookup, "__self__", None)
    if isinstance(owner, Mapping):
        return sorted(str(k) for k in owner)
    return None


def check_sources_dir(folder: Path, field_name: str = "sources.dir", *, code: str | None = None) -> Path:
    """Return ``folder`` when it exists and is a folder; raise ``UsageError`` naming it otherwise (Requirement 2.18)."""
    folder = Path(folder)
    problem = None
    if not folder.exists():
        problem = "does not exist"
    elif not folder.is_dir():
        problem = "is not a folder"
    if problem is not None:
        message = f"{field_name}: profiles folder '{folder}' {problem}"
        if code is not None:
            raise UsageError(message, code=code, field=field_name)
        raise _fail(field_name, message)
    return folder


def check_run_sources(config: RunConfig, *, adapters: AdapterLookup | None = None) -> None:
    """Check ``sources.include`` against the profiles in the run's folder, ``sources.dir`` (Requirements 2.6, 2.14, 2.18).

    Raises ``UsageError`` (field ``sources.dir``) when the folder does not
    exist or is not a folder, and (field ``sources.include``) for the first
    key that names no profile, names a profile the profile loader rejects, or
    names a profile for an adapter other than ``run.adapter``.
    """
    from tracehound import profiles  # noqa: PLC0415  (profiles imports this module)

    folder = check_sources_dir(config.sources.dir)
    checks = profiles.check_profiles(folder, adapters=adapters)
    checks = {**profiles.registry_checks(adapters=adapters), **checks}   # registry keys may be named too
    profiles.check_included(config.sources.include, config.adapter, checks, directory=folder)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

_REQUIRED = object()

STATEMENT_KEY = re.compile(r"^[a-z0-9_]{2,32}$")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
# Prefixes of common credential formats; such a value is refused even when it
# would also pass as a variable name.
_SECRET_PREFIXES = ("sk-", "sk_", "pk-", "pk_", "rk_", "ghp_", "gho_", "ghs_", "github_pat_", "xox", "akia", "asia", "aiza", "hf_", "glpat-")


def _fail(field_name: str, message: str) -> UsageError:
    table = field_name.split(".", 1)[0].split("[", 1)[0]
    return UsageError(message, code=f"config.{table}", field=field_name)


def _table(data: Mapping[str, Any], key: str, where: str) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise _fail(where, f"{where} must be a table")
    return value


def _check_keys(table: Mapping[str, Any], where: str, allowed: Sequence[str]) -> None:
    for key in table:
        if key not in allowed:
            raise _fail(f"{where}.{key}" if where else key,
                        f"unknown key {key!r} in table [{where}]" if where else f"unknown table or key {key!r}")


def _str(t: Mapping[str, Any], where: str, key: str, default: Any = _REQUIRED, *, allow_empty: bool = False) -> Any:
    name = f"{where}.{key}"
    if key not in t:
        if default is _REQUIRED:
            raise _fail(name, f"{name} is required")
        return default
    value = t[key]
    if not isinstance(value, str):
        raise _fail(name, f"{name} must be a string")
    if not allow_empty and not value.strip():
        raise _fail(name, f"{name} must not be empty")
    return value


def _int(t: Mapping[str, Any], where: str, key: str, default: int,
         lo: int | None = None, hi: int | None = None) -> int:
    name = f"{where}.{key}"
    value = t.get(key, default)
    ok = isinstance(value, int) and not isinstance(value, bool)
    if ok and lo is not None and value < lo:
        ok = False
    if ok and hi is not None and value > hi:
        ok = False
    if not ok:
        if lo is not None and hi is not None:
            rule = f"a whole number from {lo:,} to {hi:,}"
        elif lo is not None:
            rule = f"a whole number of at least {lo:,}"
        else:
            rule = "a whole number"
        raise _fail(name, f"{name} must be {rule}")
    return value


def _float(t: Mapping[str, Any], where: str, key: str, default: float, lo: float | None = None,
           *, strict_lo: bool = False) -> float:
    name = f"{where}.{key}"
    value = t.get(key, default)
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if ok and lo is not None and (value <= lo if strict_lo else value < lo):
        ok = False
    if not ok:
        if lo is None:
            rule = "a finite number"
        else:
            rule = f"a number {'greater than' if strict_lo else 'of at least'} {lo}"
        raise _fail(name, f"{name} must be {rule}")
    return float(value)


def _bool(t: Mapping[str, Any], where: str, key: str, default: bool) -> bool:
    name = f"{where}.{key}"
    value = t.get(key, default)
    if not isinstance(value, bool):
        raise _fail(name, f"{name} must be true or false")
    return value


def _date(t: Mapping[str, Any], where: str, key: str, *, required: bool) -> datetime.date | None:
    name = f"{where}.{key}"
    if key not in t:
        if required:
            raise _fail(name, f"{name} is required and must be a date such as 2025-03-01")
        return None
    value = t[key]
    if not isinstance(value, datetime.date) or isinstance(value, datetime.datetime):
        raise _fail(name, f"{name} must be a date such as 2025-03-01")
    return value


def _str_list(t: Mapping[str, Any], where: str, key: str) -> tuple[str, ...]:
    name = f"{where}.{key}"
    value = t.get(key, [])
    if not isinstance(value, list):
        raise _fail(name, f"{name} must be a list of strings")
    for i, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise _fail(name, f"{name} entry {i + 1} must be a non-empty string")
    return tuple(value)


def _path(t: Mapping[str, Any], where: str, key: str) -> Path | None:
    value = _str(t, where, key, None)
    return None if value is None else Path(value)


@functools.lru_cache(maxsize=1)
def _time_zones() -> frozenset[str]:
    return frozenset(zoneinfo.available_timezones())


def _check_timezone(name: str) -> None:
    """Raise ``UsageError`` naming ``window.timezone`` unless ``name`` is an IANA time zone that loads.

    The name must match an available zone exactly, so the result does not depend
    on whether the file system ignores case, and no path is ever opened from it.
    """
    zones = _time_zones()
    if not zones:
        raise _fail("window.timezone", "window.timezone: no time zone data is installed; install the tzdata package")
    if name not in zones:
        raise _fail("window.timezone",
                    f"window.timezone: {name!r} is not an IANA time zone name such as 'UTC' or 'Europe/London'")
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        raise _fail("window.timezone", f"window.timezone: time zone {name!r} cannot be loaded") from None


def looks_like_secret(value: str) -> bool:
    """True when a value is not a plain environment variable name or looks like a credential."""
    return ENV_NAME.fullmatch(value) is None or value.lower().startswith(_SECRET_PREFIXES)


def check_seed_url(url: Any, field_name: str = "seeds.urls") -> str:
    """Return the seed when it is an absolute http(s) URL with a non-empty host; raise ``UsageError`` otherwise."""
    if not isinstance(url, str):
        raise _fail(field_name, f"{field_name}: every seed must be a string URL")
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
    except ValueError:
        parts, host = None, None
    if parts is None or parts.scheme.lower() not in ("http", "https") or not host:
        raise _fail(field_name, f"{field_name}: seed {url!r} must be an absolute URL with scheme http or https and a non-empty host")
    return url


def check_link_list(path: Path, field_name: str = "link_list.path") -> None:
    """Check that a link list exists, can be read, is valid UTF-8 and, for a .csv file, has a ``url`` column."""
    if not path.exists():
        raise _fail(field_name, f"{field_name}: link list {str(path)!r} does not exist")
    if not path.is_file():
        raise _fail(field_name, f"{field_name}: link list {str(path)!r} is not a file")
    try:
        raw = path.read_bytes()
    except OSError:
        raise _fail(field_name, f"{field_name}: link list {str(path)!r} cannot be read") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _fail(field_name, f"{field_name}: link list {str(path)!r} is not valid UTF-8") from None
    if path.suffix.lower() == ".csv":
        header = next(csv.reader(io.StringIO(text.lstrip("\ufeff"))), [])
        if "url" not in {cell.strip().lower() for cell in header}:
            raise _fail(field_name, f"{field_name}: link list {str(path)!r} is a CSV file without a url column")


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

_TOP_LEVEL = ("run", "subject", "window", "sources", "collect", "seeds", "link_list", "statements",
              "report", "relevance", "primary", "cited_sources", "language", "model", "claims", "adapter")

_COLLECT_INTS = {
    "max_pages_per_source": 0, "max_listing_pages_per_source": 0, "max_response_bytes": 1,
    "max_listing_bytes": 1, "max_redirects": 0, "max_sitemap_depth": 0, "max_retries": 0,
    "max_hosts_in_parallel": 1, "min_full_text_chars": 0, "max_search_pages_per_source": 0,
    "max_archive_requests_per_source": 1, "max_auto_profiles": 0,
}


def load_run_config(path: Path, *, adapters: AdapterLookup | None = None,
                    sources_dir: Path | None = None) -> RunConfig:
    """Read and check ``run.toml``. Raises ``UsageError`` naming the first invalid field.

    ``sources_dir`` is the profiles folder used when the file sets no ``[sources] dir``.
    """
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError:
        raise UsageError(f"run configuration {str(path)!r} cannot be read", code="config.file", field=None) from None
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise UsageError(f"run configuration {str(path)!r} is not valid UTF-8", code="config.file") from None
    except tomllib.TOMLDecodeError as exc:
        raise UsageError(f"run configuration {str(path)!r} is not valid TOML: {exc}", code="config.file") from None
    return parse_run_config(data, base_dir=path.parent, adapters=adapters, sources_dir=sources_dir)


def _absolute(base: Path, path: Path) -> Path:
    """``path`` made absolute against ``base`` and normalised, without following links."""
    return path if path.is_absolute() else Path(os.path.abspath(base / path))


def parse_run_config(data: Mapping[str, Any], *, base_dir: Path, adapters: AdapterLookup | None = None,
                     sources_dir: Path | None = None) -> RunConfig:
    """Check parsed ``run.toml`` data; relative paths are checked against ``base_dir``.

    A relative ``[sources] dir`` is resolved against ``base_dir``. Without one,
    the profiles folder is ``sources_dir`` (default ``./sources``) resolved
    against the working folder.
    """
    lookup = adapters or default_adapter_lookup
    _check_keys(data, "", _TOP_LEVEL)

    # [run]
    run = _table(data, "run", "run")
    _check_keys(run, "run", ("name", "adapter", "topic", "project_url"))
    name = _str(run, "run", "name")
    adapter_name = _str(run, "run", "adapter")
    adapter = lookup(adapter_name)
    if adapter is None:
        # Requirement 5.9: name the unknown adapter and list the registered ones.
        names = _registered_names(lookup)
        listed = "" if names is None else "; registered adapters: " + (", ".join(names) if names else "none")
        raise _fail("run.adapter", f"run.adapter: no adapter named {adapter_name!r} is registered{listed}")
    topic = _str(run, "run", "topic")
    project_url = _str(run, "run", "project_url", DEFAULT_PROJECT_URL)

    # [subject]
    st = _table(data, "subject", "subject")
    _check_keys(st, "subject", ("name", "aliases"))
    subject_name = _str(st, "subject", "name")
    aliases_raw = st.get("aliases", [])
    if not isinstance(aliases_raw, list):
        raise _fail("subject.aliases", "subject.aliases must be a list of strings")
    seen_aliases: set[str] = set()
    for i, alias in enumerate(aliases_raw):
        if not isinstance(alias, str) or not alias.strip():
            raise _fail("subject.aliases", f"subject.aliases entry {i + 1} must be a non-empty string")
        folded = alias.casefold()
        if folded in seen_aliases:
            raise _fail("subject.aliases", f"subject.aliases entry {i + 1} ({alias!r}) repeats another alias")
        seen_aliases.add(folded)
    subject = Subject(subject_name, tuple(aliases_raw))

    # [window]
    wt = _table(data, "window", "window")
    _check_keys(wt, "window", ("start", "end", "timezone", "event"))
    start = _date(wt, "window", "start", required=True)
    end = _date(wt, "window", "end", required=True)
    assert start is not None and end is not None
    if start > end:
        raise _fail("window.start", "window.start must not be later than window.end")
    timezone = _str(wt, "window", "timezone", "UTC")
    _check_timezone(timezone)
    event = _date(wt, "window", "event", required=False)
    if event is not None and not start <= event <= end:
        raise _fail("window.event", "window.event must lie within the window (window.start to window.end)")
    window = Window(start, end, timezone, event)

    # [sources]
    srt = _table(data, "sources", "sources")
    _check_keys(srt, "sources", ("include", "dir"))
    sources = _str_list(srt, "sources", "include")
    dir_value = _str(srt, "sources", "dir", None)
    if dir_value is None:
        # No [sources] dir: the caller's folder (the --sources-dir value), read from the working folder.
        sources_folder = _absolute(Path.cwd(), Path(sources_dir) if sources_dir is not None else DEFAULT_SOURCES_DIR)
    else:
        sources_folder = _absolute(base_dir, Path(dir_value))
    sources_settings = SourcesSettings(sources, sources_folder)

    # [collect]
    ct = _table(data, "collect", "collect")
    _check_keys(ct, "collect", [f.name for f in fields(CollectSettings)])
    defaults = CollectSettings()
    collect_values: dict[str, Any] = {k: _int(ct, "collect", k, getattr(defaults, k), lo) for k, lo in _COLLECT_INTS.items()}
    collect_values["timeout_seconds"] = _float(ct, "collect", "timeout_seconds", defaults.timeout_seconds, 0.0, strict_lo=True)
    collect_values["default_min_interval_seconds"] = _float(
        ct, "collect", "default_min_interval_seconds", defaults.default_min_interval_seconds, 0.0)
    collect_values["archive_fallback"] = _bool(ct, "collect", "archive_fallback", False)
    collect_values["archive_min_interval_seconds"] = _float(
        ct, "collect", "archive_min_interval_seconds", defaults.archive_min_interval_seconds, 1.0)
    collect_values["max_wait_seconds"] = _float(ct, "collect", "max_wait_seconds", defaults.max_wait_seconds, 0.0)
    collect = CollectSettings(**collect_values)

    # [seeds], news only
    if "seeds" in data:
        domain = getattr(adapter, "domain", adapter_name)
        if domain != "news":
            raise _fail("seeds", f"[seeds] is accepted for the news adapter only; seeds for adapter {adapter_name!r} go in [adapter]")
    sdt = _table(data, "seeds", "seeds")
    _check_keys(sdt, "seeds", ("urls", "follow_depth", "max_links_per_document", "max_upstream_pages"))
    urls_raw = sdt.get("urls", [])
    if not isinstance(urls_raw, list):
        raise _fail("seeds.urls", "seeds.urls must be a list of URLs")
    seed_urls = tuple(check_seed_url(u) for u in urls_raw)
    seeds = SeedSettings(
        urls=seed_urls,
        follow_depth=_int(sdt, "seeds", "follow_depth", 2, 0, 3),
        max_links_per_document=_int(sdt, "seeds", "max_links_per_document", 30, 1, 100),
        max_upstream_pages=_int(sdt, "seeds", "max_upstream_pages", 100, 0, 1000),
    )

    # [link_list]
    lt = _table(data, "link_list", "link_list")
    _check_keys(lt, "link_list", ("path", "add_missing"))
    ll_path = _path(lt, "link_list", "path")
    add_missing = _bool(lt, "link_list", "add_missing", False)
    if ll_path is not None:
        check_link_list(ll_path if ll_path.is_absolute() else base_dir / ll_path)
    elif add_missing:
        raise _fail("link_list.add_missing", "link_list.add_missing needs link_list.path")
    link_list = LinkListSettings(ll_path, add_missing)

    # [[statements]]
    statements = _statements(data.get("statements", []), window)

    # [report]
    rt = _table(data, "report", "report")
    _check_keys(rt, "report", ("max_findings", "findings_rules", "min_n", "summary_words"))
    report = ReportSettings(
        max_findings=_int(rt, "report", "max_findings", 6, 0, 12),
        findings_rules=_path(rt, "report", "findings_rules"),
        min_n=_int(rt, "report", "min_n", 10, 1),
        summary_words=_int(rt, "report", "summary_words", 60, 1),
    )

    # [relevance]
    rv = _table(data, "relevance", "relevance")
    _check_keys(rv, "relevance", ("min_mentions", "headline_counts_double", "keywords_any", "listing_prefilter"))
    relevance = RelevanceSettings(
        min_mentions=_int(rv, "relevance", "min_mentions", 1, 1),
        headline_counts_double=_bool(rv, "relevance", "headline_counts_double", True),
        keywords_any=_str_list(rv, "relevance", "keywords_any"),
        listing_prefilter=_bool(rv, "relevance", "listing_prefilter", True),
    )

    # [primary]
    pt = _table(data, "primary", "primary")
    _check_keys(pt, "primary", ("domains", "urls"))
    primary = PrimarySettings(_str_list(pt, "primary", "domains"), _str_list(pt, "primary", "urls"))

    # [[cited_sources]]
    cited = _cited_sources(data.get("cited_sources", []), sources)


    # [language]
    lgt = _table(data, "language", "language")
    _check_keys(lgt, "language", ("loaded_words",))
    language = LanguageSettings(_str_list(lgt, "language", "loaded_words"))

    # [model] and [model.http]
    model = _model(_table(data, "model", "model"))

    # [claims]
    clt = _table(data, "claims", "claims")
    _check_keys(clt, "claims", ("merge",))
    claims = ClaimsSettings(merge=_bool(clt, "claims", "merge", True))

    # [adapter], checked by the named adapter
    adapter_settings = _table(data, "adapter", "adapter")
    problems = list(adapter.check_settings(adapter_settings))
    if problems:
        listed = "; ".join(problems)
        raise _fail("adapter", f"[adapter] table rejected by adapter {adapter_name!r}: {listed}")

    return RunConfig(
        name=name, adapter=adapter_name, topic=topic, subject=subject, window=window, sources=sources_settings,
        collect=collect, relevance=relevance, primary=primary, cited_sources=cited,
        language=language, model=model, seeds=seeds, link_list=link_list, statements=statements,
        report=report, claims=claims, adapter_settings=dict(adapter_settings), project_url=project_url,
    )


def _statements(raw: Any, window: Window) -> tuple[StatementSpec, ...]:
    if not isinstance(raw, list):
        raise _fail("statements", "[[statements]] must be a list of tables")
    out: list[StatementSpec] = []
    keys: set[str] = set()
    for i, entry in enumerate(raw):
        where = f"statements[{i}]"
        if not isinstance(entry, dict):
            raise _fail(where, f"statements entry {i + 1} must be a table")
        _check_keys(entry, where, ("key", "label", "date", "primary_url", "patterns"))
        key = _str(entry, where, "key")
        if not STATEMENT_KEY.fullmatch(key):
            raise _fail(f"{where}.key", f"statements entry {i + 1}: key {key!r} must match ^[a-z0-9_]{{2,32}}$")
        if key in keys:
            raise _fail(f"{where}.key", f"statements entry {i + 1}: key {key!r} duplicates another entry's key")
        keys.add(key)
        label = _str(entry, where, "label")
        date = _date(entry, where, "date", required=True)
        assert date is not None
        if not window.contains(date):
            raise _fail(f"{where}.date", f"statements entry {i + 1} ({key}): date must lie within the window")
        primary_url = _str(entry, where, "primary_url", None)
        patterns_raw = entry.get("patterns", [])
        if not isinstance(patterns_raw, list):
            raise _fail(f"{where}.patterns", f"statements entry {i + 1} ({key}): patterns must be a list of strings")
        for j, pattern in enumerate(patterns_raw):
            if not isinstance(pattern, str) or not 2 <= len(pattern) <= 120:
                raise _fail(f"{where}.patterns",
                            f"statements entry {i + 1} ({key}): pattern {j + 1} must be a string of 2 to 120 characters")
        if primary_url is None and not patterns_raw:
            raise _fail(where, f"statements entry {i + 1} ({key}): needs a primary_url or at least one pattern")
        out.append(StatementSpec(key, label, date, primary_url, tuple(patterns_raw)))
    return tuple(out)


def _cited_sources(raw: Any, sources: tuple[str, ...]) -> tuple[CitedSourceName, ...]:
    if not isinstance(raw, list):
        raise _fail("cited_sources", "[[cited_sources]] must be a list of tables")
    out: list[CitedSourceName] = []
    keys: set[str] = set()
    for i, entry in enumerate(raw):
        where = f"cited_sources[{i}]"
        if not isinstance(entry, dict):
            raise _fail(where, f"cited_sources entry {i + 1} must be a table")
        _check_keys(entry, where, ("key", "name", "aliases", "domains", "kind", "region"))
        key = _str(entry, where, "key")
        if key in keys:
            raise _fail(f"{where}.key", f"cited_sources key {key!r} is used by more than one entry")
        if key in sources:
            raise _fail(f"{where}.key", f"cited_sources key {key!r} equals a key in sources.include")
        keys.add(key)
        out.append(CitedSourceName(
            key=key,
            name=_str(entry, where, "name"),
            aliases=_str_list(entry, where, "aliases"),
            domains=_str_list(entry, where, "domains"),
            kind=_str(entry, where, "kind"),
            region=_str(entry, where, "region", None),
        ))
    return tuple(out)


def _is_loopback_url(url: str) -> bool:
    """Whether ``url``'s host is ``localhost`` or a loopback address (127.0.0.0/8, ::1)."""
    import ipaddress  # noqa: PLC0415
    import urllib.parse  # noqa: PLC0415

    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        return False
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _model(mt: Mapping[str, Any]) -> ModelSettings:
    _check_keys(mt, "model", ("provider", "tone_batch_size", "claim_groups_per_call", "samples_per_group", "http"))
    provider = _str(mt, "model", "provider", "agent")
    if provider not in ("agent", "http", "fake"):
        raise _fail("model.provider", "model.provider must be one of agent, http or fake")
    http = None
    if "http" in mt:
        ht = mt["http"]
        if not isinstance(ht, dict):
            raise _fail("model.http", "model.http must be a table")
        _check_keys(ht, "model.http", ("base_url", "model", "api_key_env", "paid", "temperature"))
        base_url = _str(ht, "model.http", "base_url")
        model_name = _str(ht, "model.http", "model")
        api_key_env: str | None = "TRACEHOUND_API_KEY"
        if "api_key_env" in ht:
            value = ht["api_key_env"]
            if not isinstance(value, str):
                raise _fail("model.http.api_key_env", "model.http.api_key_env must be the name of an environment variable")
            if value == "":
                api_key_env = None
            elif looks_like_secret(value):
                # The value is never echoed: it may be a real key.
                raise _fail("model.http.api_key_env",
                            "model.http.api_key_env must name an environment variable, not hold a key; "
                            "put the key in the environment and name the variable here")
            else:
                api_key_env = value
        paid = _bool(ht, "model.http", "paid", True)
        if not paid and not _is_loopback_url(base_url):
            raise _fail("model.http.paid", "model.http.paid = false is allowed only for a local server "
                        "(127.0.0.1, ::1 or localhost); a remote provider counts as paid")
        http = HttpProviderSettings(
            base_url=base_url,
            model=model_name,
            api_key_env=api_key_env,
            paid=paid,
            temperature=_float(ht, "model.http", "temperature", 0.0, 0.0),
        )
    return ModelSettings(
        provider=provider,
        tone_batch_size=_int(mt, "model", "tone_batch_size", 50, 1),
        claim_groups_per_call=_int(mt, "model", "claim_groups_per_call", 20, 1),
        samples_per_group=_int(mt, "model", "samples_per_group", 5, 1),
        http=http,
    )


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_str(value: str) -> str:
    out = ['"']
    for ch in value:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _toml_key(key: str) -> str:
    return key if _BARE_KEY.fullmatch(key) else _toml_str(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        text = repr(value)
        return text if any(c in text for c in ".en") else f"{text}.0"
    if isinstance(value, str):
        return _toml_str(value)
    if isinstance(value, Path):
        return _toml_str(str(value))
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{_toml_key(str(k))} = {_toml_value(v)}" for k, v in value.items()) + "}"
    raise TypeError(f"cannot write a value of type {type(value).__name__} to run.toml")


RUN_TEMPLATE = """\
# tracehound run configuration
[run]
name = {name}
adapter = {adapter}
topic = {topic}
project_url = {project_url}

[subject]
name = {subject_name}
aliases = {aliases}

[window]
start = {start}
end = {end}
timezone = {timezone}
{event_line}
[sources]
include = {sources}
dir = {sources_dir}

[collect]
{collect}
[relevance]
min_mentions = {min_mentions}
headline_counts_double = {headline_counts_double}
keywords_any = {keywords_any}
listing_prefilter = {listing_prefilter}

[primary]
domains = {primary_domains}
urls = {primary_urls}


[language]
loaded_words = {loaded_words}

[report]
max_findings = {max_findings}
min_n = {min_n}
summary_words = {summary_words}
{findings_rules_line}
[link_list]
{link_list_path_line}add_missing = {add_missing}

[model]
provider = {provider}
tone_batch_size = {tone_batch_size}
claim_groups_per_call = {claim_groups_per_call}
samples_per_group = {samples_per_group}
"""


def render_run_config(config: RunConfig) -> str:
    """The ``run.toml`` text for a configuration."""
    v = _toml_value
    c = config
    text = RUN_TEMPLATE.format(
        name=v(c.name), adapter=v(c.adapter), topic=v(c.topic), project_url=v(c.project_url),
        subject_name=v(c.subject.name), aliases=v(c.subject.aliases),
        start=v(c.window.start), end=v(c.window.end), timezone=v(c.window.timezone),
        event_line=f"event = {v(c.window.event)}\n" if c.window.event is not None else "",
        sources=v(c.sources.include), sources_dir=v(c.sources.dir),
        collect="".join(f"{f.name} = {v(getattr(c.collect, f.name))}\n" for f in fields(CollectSettings)),
        min_mentions=v(c.relevance.min_mentions), headline_counts_double=v(c.relevance.headline_counts_double),
        keywords_any=v(c.relevance.keywords_any), listing_prefilter=v(c.relevance.listing_prefilter),
        primary_domains=v(c.primary.domains), primary_urls=v(c.primary.urls),
        loaded_words=v(c.language.loaded_words),
        max_findings=v(c.report.max_findings), min_n=v(c.report.min_n),
        summary_words=v(c.report.summary_words),
        findings_rules_line=(f"findings_rules = {v(c.report.findings_rules)}\n"
                             if c.report.findings_rules is not None else ""),
        link_list_path_line=f"path = {v(c.link_list.path)}\n" if c.link_list.path is not None else "",
        add_missing=v(c.link_list.add_missing),
        provider=v(c.model.provider), tone_batch_size=v(c.model.tone_batch_size),
        claim_groups_per_call=v(c.model.claim_groups_per_call), samples_per_group=v(c.model.samples_per_group),
    )
    parts = [text]
    if c.claims != ClaimsSettings():
        parts.append(f"\n[claims]\nmerge = {v(c.claims.merge)}\n")
    if c.model.http is not None:
        h = c.model.http
        parts.append(
            "\n[model.http]\n"
            f"base_url = {v(h.base_url)}\n"
            f"model = {v(h.model)}\n"
            f"api_key_env = {v(h.api_key_env if h.api_key_env is not None else '')}\n"
            f"paid = {v(h.paid)}\n"
            f"temperature = {v(h.temperature)}\n"
        )
    if c.seeds != SeedSettings():
        s = c.seeds
        parts.append(
            "\n[seeds]\n"
            f"urls = {v(s.urls)}\n"
            f"follow_depth = {v(s.follow_depth)}\n"
            f"max_links_per_document = {v(s.max_links_per_document)}\n"
            f"max_upstream_pages = {v(s.max_upstream_pages)}\n"
        )
    for cs in c.cited_sources:
        parts.append(
            "\n[[cited_sources]]\n"
            f"key = {v(cs.key)}\n"
            f"name = {v(cs.name)}\n"
            f"aliases = {v(cs.aliases)}\n"
            f"domains = {v(cs.domains)}\n"
            f"kind = {v(cs.kind)}\n"
            + (f"region = {v(cs.region)}\n" if cs.region is not None else "")
        )
    for st in c.statements:
        parts.append(
            "\n[[statements]]\n"
            f"key = {v(st.key)}\n"
            f"label = {v(st.label)}\n"
            f"date = {v(st.date)}\n"
            + (f"primary_url = {v(st.primary_url)}\n" if st.primary_url is not None else "")
            + f"patterns = {v(st.patterns)}\n"
        )
    if c.adapter_settings:
        parts.append("\n[adapter]\n" + "".join(f"{_toml_key(str(k))} = {v(val)}\n"
                                                for k, val in c.adapter_settings.items()))
    return "".join(parts)


def write_run_config(config: RunConfig, path: Path) -> None:
    """Write ``run.toml`` from template text (UTF-8, LF line endings)."""
    Path(path).write_text(render_run_config(config), encoding="utf-8", newline="\n")
