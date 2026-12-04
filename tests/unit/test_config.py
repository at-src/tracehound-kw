"""Smoke tests for the run configuration loader and writer."""

import datetime

import pytest

from tracehound.config import Subject, count_mentions, load_run_config, write_run_config
from tracehound.errors import UsageError


class _StubAdapter:
    """Accepts an empty [adapter] table and reports every key otherwise."""

    def __init__(self, domain: str) -> None:
        self.domain = domain

    def check_settings(self, raw):
        return [f"unknown key {k!r} in table [adapter]" for k in raw]


ADAPTERS = {"news": _StubAdapter("news"), "papers": _StubAdapter("papers")}.get

VALID_NEWS = """\
[run]
name = "demo"
adapter = "news"
topic = "Coverage of the Example Person resignation"

[subject]
name = "Example Person"
aliases = ["E. Person"]

[window]
start = 2025-03-01
end = 2025-03-31
event = 2025-03-10

[sources]
include = ["examplewire"]

[relevance]
min_mentions = 2

[[cited_sources]]
key = "exampleagency"
name = "Example Agency"
kind = "official body"

[seeds]
urls = ["https://www.examplenews.co.uk/news/example-123"]

[[statements]]
key = "agency_statement"
label = "Example Agency statement"
date = 2025-03-18
patterns = ["not proven"]
"""


def _write(tmp_path, text):
    path = tmp_path / "run.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_news_config_loads_and_round_trips(tmp_path):
    """A valid file loads with its values, and writing then loading gives an equal config (Requirements 2.10, 2.12)."""
    config = load_run_config(_write(tmp_path, VALID_NEWS), adapters=ADAPTERS)
    assert config.adapter == "news"
    assert config.subject == Subject("Example Person", ("E. Person",))
    assert config.window.side(datetime.date(2025, 3, 10)) == "after"
    assert config.window.side(datetime.date(2025, 3, 9)) == "before"
    assert config.relevance.min_mentions == 2
    assert config.statements[0].key == "agency_statement"
    assert config.collect.archive_fallback is False

    out = tmp_path / "out" / "run.toml"
    out.parent.mkdir()
    write_run_config(config, out)
    assert load_run_config(out, adapters=ADAPTERS) == config


def test_window_start_after_end_is_rejected(tmp_path):
    """window.start later than window.end fails with USAGE naming the field (Requirement 2.2)."""
    text = VALID_NEWS.replace("start = 2025-03-01", "start = 2025-04-01")
    with pytest.raises(UsageError) as info:
        load_run_config(_write(tmp_path, text), adapters=ADAPTERS)
    assert info.value.field == "window.start"


def test_literal_key_is_refused_without_echo(tmp_path):
    """A key-like api_key_env is refused and its value never appears in the message (Requirement 2.9)."""
    secret = "sk-test-not-a-real-key-123"
    text = VALID_NEWS + f'\n[model]\nprovider = "http"\n[model.http]\nbase_url = "http://127.0.0.1:1/v1"\nmodel = "m"\napi_key_env = "{secret}"\n'
    with pytest.raises(UsageError) as info:
        load_run_config(_write(tmp_path, text), adapters=ADAPTERS)
    assert info.value.field == "model.http.api_key_env"
    assert secret not in str(info.value)


def test_count_mentions_counts_overlaps_once():
    """Mentions are word-bounded, case-insensitive, and an overlapping alias counts once (Requirement 10.1)."""
    subject = Subject("Example Person", ("Person",))
    assert count_mentions("example person met PERSON; Personal views aside.", subject) == 2


@pytest.mark.parametrize("key", ["0\n", "plain", "has space", "dotted.key", 'quote"d', "back\\slash", "é", "tab\t", ""])
def test_toml_key_round_trips(key):
    """Any [adapter] key, including one ending in a newline, is written so TOML reads back the same key (Requirement 2.12)."""
    import tomllib

    from tracehound.config import _toml_key

    assert tomllib.loads(f"{_toml_key(key)} = 1\n") == {key: 1}


def test_trailing_newline_does_not_pass_whole_string_patterns(tmp_path):
    """A statement key or variable name with a trailing newline is not accepted as valid (Requirements 2.9, 41.5)."""
    from tracehound.config import looks_like_secret

    assert looks_like_secret("SOME_VAR\n")
    text = VALID_NEWS.replace('key = "agency_statement"', 'key = "agency_statement\\n"')
    with pytest.raises(UsageError) as info:
        load_run_config(_write(tmp_path, text), adapters=ADAPTERS)
    assert info.value.field == "statements[0].key"


def test_claims_merge_setting(tmp_path):
    """[claims] merge defaults to true, false round-trips, and a non-boolean is refused naming the field
    (spec more-adapters, Requirement 12.5)."""
    assert load_run_config(_write(tmp_path, VALID_NEWS), adapters=ADAPTERS).claims.merge is True
    config = load_run_config(_write(tmp_path, VALID_NEWS + "\n[claims]\nmerge = false\n"), adapters=ADAPTERS)
    assert config.claims.merge is False
    out = tmp_path / "out" / "run.toml"
    out.parent.mkdir()
    write_run_config(config, out)
    assert load_run_config(out, adapters=ADAPTERS) == config
    with pytest.raises(UsageError) as info:
        load_run_config(_write(tmp_path, VALID_NEWS + '\n[claims]\nmerge = "yes"\n'), adapters=ADAPTERS)
    assert info.value.field == "claims.merge"
