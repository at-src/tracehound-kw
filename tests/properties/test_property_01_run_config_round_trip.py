"""Property 1: writing a valid run configuration and loading it back gives an equal configuration.

Validates: Requirements 2.10, 2.11.
"""

# tracehound-v1 Property 1: Run configuration round trip

from __future__ import annotations

import datetime
import string
import tempfile
import zoneinfo
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.config import (
    ENV_NAME,
    STATEMENT_KEY,
    CitedSourceName,
    CollectSettings,
    ExcerptSettings,
    HttpProviderSettings,
    LanguageSettings,
    LinkListSettings,
    ModelSettings,
    PrimarySettings,
    RelevanceSettings,
    ReportSettings,
    RunConfig,
    SeedSettings,
    SourcesSettings,
    StatementSpec,
    Subject,
    Window,
    load_run_config,
    looks_like_secret,
    write_run_config,
)


class _StubAdapter:
    """Accepts any [adapter] table."""

    def __init__(self, domain: str) -> None:
        self.domain = domain

    def check_settings(self, raw):
        return []


ADAPTERS = {"news": _StubAdapter("news"), "papers": _StubAdapter("papers")}.get

# Link list files created next to run.toml for each example.
LINK_LISTS = {"links.txt": "https://example.org/a\n", "lists/links.csv": "url,note\nhttps://example.org/b,x\n"}

MAX_INT = 2**53

# Any Unicode text that UTF-8 can carry (no surrogates), including quotes,
# backslashes and control characters that the writer must escape.
text = st.text(st.characters(codec="utf-8"), max_size=30)
nonblank = text.filter(lambda s: s.strip() != "")
nonblank_list = st.lists(nonblank, max_size=4).map(tuple)
finite_float = st.floats(allow_nan=False, allow_infinity=False)


def at_least(lo: int) -> st.SearchStrategy[int]:
    return st.integers(lo, MAX_INT)


def float_at_least(lo: float, *, strict: bool = False) -> st.SearchStrategy[float]:
    return st.floats(min_value=lo, max_value=1e12, allow_nan=False, exclude_min=strict)


# Any IANA time zone name the loader accepts.
time_zones = st.sampled_from(sorted(zoneinfo.available_timezones()))

dates = st.dates(datetime.date(1900, 1, 1), datetime.date(2100, 12, 31))

path_part = st.text(string.ascii_letters + string.digits + "_-", min_size=1, max_size=8)
rel_path = st.lists(path_part, min_size=1, max_size=3).map(lambda parts: Path(*parts))
# An absolute profiles folder, as init records it; it need not exist for the round trip.
abs_path = rel_path.map(lambda p: Path(Path.cwd().anchor) / p)

host = st.text(string.ascii_lowercase + string.digits, min_size=1, max_size=10)
seed_url = st.builds(lambda scheme, h, p: f"{scheme}://{h}.example/{p}",
                     st.sampled_from(["http", "https"]), host, path_part)

env_name = st.from_regex(ENV_NAME, fullmatch=True).filter(lambda s: not looks_like_secret(s))

toml_scalar = st.one_of(st.booleans(), st.integers(-MAX_INT, MAX_INT), finite_float, text, dates)
toml_value = st.recursive(
    toml_scalar,
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(nonblank, inner, max_size=3),
    max_leaves=6,
)


@st.composite
def windows(draw) -> Window:
    start = draw(dates)
    end = draw(st.dates(start, datetime.date(2100, 12, 31)))
    event = draw(st.none() | st.dates(start, end))
    return Window(start, end, draw(time_zones), event)


@st.composite
def subjects(draw) -> Subject:
    aliases = draw(st.lists(nonblank, max_size=4, unique_by=str.casefold))
    return Subject(draw(nonblank), tuple(aliases))


collect_settings = st.builds(
    CollectSettings,
    max_pages_per_source=at_least(0), max_listing_pages_per_source=at_least(0),
    max_response_bytes=at_least(1), max_listing_bytes=at_least(1), max_redirects=at_least(0),
    max_sitemap_depth=at_least(0), timeout_seconds=float_at_least(0.0, strict=True),
    default_min_interval_seconds=float_at_least(0.0), max_retries=at_least(0),
    max_hosts_in_parallel=at_least(1), min_full_text_chars=at_least(0), archive_fallback=st.booleans(),
    max_search_pages_per_source=at_least(0), max_archive_requests_per_source=at_least(1),
    archive_min_interval_seconds=float_at_least(1.0),
)

seed_settings = st.builds(
    SeedSettings,
    urls=st.lists(seed_url, max_size=3).map(tuple),
    follow_depth=st.integers(0, 3), max_links_per_document=st.integers(1, 100),
    max_upstream_pages=st.integers(0, 1000),
)

http_settings = st.builds(
    HttpProviderSettings,
    base_url=nonblank, model=nonblank, api_key_env=st.none() | env_name,
    paid=st.just(True), temperature=float_at_least(0.0),
) | st.builds(
    # paid = false is valid only for a loopback server.
    HttpProviderSettings,
    base_url=st.sampled_from(["http://127.0.0.1:8000/v1", "http://localhost:11434/v1", "http://[::1]:8080/v1"]),
    model=nonblank, api_key_env=st.none() | env_name, paid=st.just(False), temperature=float_at_least(0.0),
)

model_settings = st.builds(
    ModelSettings,
    provider=st.sampled_from(["agent", "http", "fake"]), tone_batch_size=at_least(1),
    claim_groups_per_call=at_least(1), samples_per_group=at_least(1), http=st.none() | http_settings,
)

relevance_settings = st.builds(
    RelevanceSettings,
    min_mentions=at_least(1), headline_counts_double=st.booleans(),
    keywords_any=nonblank_list, listing_prefilter=st.booleans(),
)

report_settings = st.builds(
    ReportSettings,
    max_findings=st.integers(0, 12), findings_rules=st.none() | rel_path, min_n=at_least(1),
)

link_list_settings = st.one_of(
    st.just(LinkListSettings()),
    st.builds(LinkListSettings, path=st.sampled_from([Path(p) for p in LINK_LISTS]), add_missing=st.booleans()),
)


@st.composite
def statements(draw, window: Window) -> tuple[StatementSpec, ...]:
    keys = draw(st.lists(st.from_regex(STATEMENT_KEY, fullmatch=True), max_size=3, unique=True))
    out = []
    for key in keys:
        primary_url = draw(st.none() | nonblank)
        min_patterns = 1 if primary_url is None else 0
        patterns = draw(st.lists(st.text(st.characters(codec="utf-8"), min_size=2, max_size=120),
                                 min_size=min_patterns, max_size=3))
        out.append(StatementSpec(key, draw(nonblank), draw(st.dates(window.start, window.end)),
                                 primary_url, tuple(patterns)))
    return tuple(out)


@st.composite
def cited_sources(draw, sources: tuple[str, ...]) -> tuple[CitedSourceName, ...]:
    keys = draw(st.lists(nonblank.filter(lambda k: k not in sources), max_size=3, unique=True))
    return tuple(
        CitedSourceName(key=key, name=draw(nonblank), aliases=draw(nonblank_list), domains=draw(nonblank_list),
                        kind=draw(nonblank), region=draw(st.none() | nonblank))
        for key in keys
    )


@st.composite
def run_configs(draw) -> RunConfig:
    adapter = draw(st.sampled_from(["news", "papers"]))
    window = draw(windows())
    sources = draw(nonblank_list)
    return RunConfig(
        name=draw(nonblank),
        adapter=adapter,
        topic=draw(nonblank),
        subject=draw(subjects()),
        window=window,
        sources=SourcesSettings(sources, draw(abs_path)),
        collect=draw(collect_settings),
        relevance=draw(relevance_settings),
        primary=PrimarySettings(draw(nonblank_list), draw(nonblank_list)),
        cited_sources=draw(cited_sources(sources)),
        excerpts=ExcerptSettings(draw(at_least(1)), draw(at_least(0))),
        language=LanguageSettings(draw(nonblank_list)),
        model=draw(model_settings),
        seeds=draw(seed_settings) if adapter == "news" else SeedSettings(),
        link_list=draw(link_list_settings),
        statements=draw(statements(window)),
        report=draw(report_settings),
        adapter_settings=draw(st.dictionaries(nonblank, toml_value, max_size=4)),
        project_url=draw(nonblank),
    )


@settings(max_examples=100, deadline=None)
@given(config=run_configs())
def test_run_config_round_trip(config: RunConfig) -> None:
    """Writing any valid configuration gives text the loader accepts, and loading it gives an equal config.

    Validates: Requirements 2.10, 2.11.
    """
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name, content in LINK_LISTS.items():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        path = folder / "run.toml"
        write_run_config(config, path)
        assert load_run_config(path, adapters=ADAPTERS) == config
