"""Unit tests for the run configuration rules: each invalid value fails with USAGE and names its field."""

import copy
import datetime
import tomllib
from pathlib import Path

import pytest

from tracehound.config import parse_run_config
from tracehound.errors import ExitCode, UsageError, exit_code_for
from tests.unit.test_config import ADAPTERS, VALID_NEWS

BASE = tomllib.loads(VALID_NEWS)


def _data():
    return copy.deepcopy(BASE)


def _reject(data, tmp_path, field, *in_message):
    """Parse, expect a USAGE failure on ``field``, and check the message names each given text."""
    with pytest.raises(UsageError) as info:
        parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS)
    exc = info.value
    assert exit_code_for(exc) == ExitCode.USAGE
    assert exc.field == field
    assert exc.code == "config." + field.split(".", 1)[0].split("[", 1)[0]
    for text in in_message:
        assert text in exc.message
    return exc


def test_base_config_is_valid(tmp_path):
    """The shared base configuration passes, so each rejection below comes from the one changed value (Requirement 2.10)."""
    config = parse_run_config(_data(), base_dir=tmp_path, adapters=ADAPTERS)
    assert config.name == "demo"


# --- window (Requirement 2.2) ---------------------------------------------------------


@pytest.mark.parametrize("key", ["start", "end"])
def test_window_date_missing(tmp_path, key):
    """A missing window.start or window.end fails with USAGE naming the field (Requirement 2.2)."""
    data = _data()
    del data["window"][key]
    _reject(data, tmp_path, f"window.{key}", f"window.{key}")


@pytest.mark.parametrize("key", ["start", "end"])
@pytest.mark.parametrize("value", ["2025-03-01", 20250301, datetime.datetime(2025, 3, 1, 12, 0)])
def test_window_date_not_a_date(tmp_path, key, value):
    """A window.start or window.end that is a string, number or date-time fails naming the field (Requirement 2.2)."""
    data = _data()
    data["window"][key] = value
    _reject(data, tmp_path, f"window.{key}", f"window.{key}")


def test_window_start_later_than_end(tmp_path):
    """window.start later than window.end fails naming window.start (Requirement 2.2)."""
    data = _data()
    data["window"]["start"] = datetime.date(2025, 4, 1)
    _reject(data, tmp_path, "window.start", "window.start", "window.end")


@pytest.mark.parametrize("event", [datetime.date(2025, 2, 28), datetime.date(2025, 4, 1)])
def test_window_event_outside_window(tmp_path, event):
    """window.event before window.start or after window.end fails naming window.event (Requirement 2.2)."""
    data = _data()
    data["window"]["event"] = event
    _reject(data, tmp_path, "window.event", "window.event")


@pytest.mark.parametrize("event", [datetime.date(2025, 3, 1), datetime.date(2025, 3, 31)])
def test_window_event_on_window_edges_is_accepted(tmp_path, event):
    """window.event on window.start or window.end is inside the window (Requirement 2.2)."""
    data = _data()
    data["window"]["event"] = event
    assert parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS).window.event == event


@pytest.mark.parametrize("zone", ["UTC", "Europe/London", "America/New_York", "Asia/Kolkata"])
def test_window_timezone_iana_name_is_accepted(tmp_path, zone):
    """window.timezone accepts an IANA time zone name, and UTC is the default (design Component 1.2, Window)."""
    data = _data()
    assert parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS).window.timezone == "UTC"
    data["window"]["timezone"] = zone
    assert parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS).window.timezone == zone


@pytest.mark.parametrize("zone", ["Mars/Olympus_Mons", "London", "America", "../etc/passwd", "/UTC",
                                  "Europe/London\x00", "utc+1", "   "])
def test_window_timezone_unknown_name_is_rejected(tmp_path, zone):
    """A window.timezone that is not an IANA time zone name fails with USAGE naming window.timezone
    (design Component 1.2, Window)."""
    data = _data()
    data["window"]["timezone"] = zone
    _reject(data, tmp_path, "window.timezone", "window.timezone")


# --- subject (Requirement 2.3) --------------------------------------------------------


@pytest.mark.parametrize("name", ["", "   "])
def test_subject_name_empty(tmp_path, name):
    """An empty subject.name fails naming the field (Requirement 2.3)."""
    data = _data()
    data["subject"]["name"] = name
    _reject(data, tmp_path, "subject.name", "subject.name")


@pytest.mark.parametrize("alias", ["", "  "])
def test_subject_alias_empty(tmp_path, alias):
    """An empty alias fails naming subject.aliases (Requirement 2.3)."""
    data = _data()
    data["subject"]["aliases"] = ["E. Person", alias]
    _reject(data, tmp_path, "subject.aliases", "subject.aliases", "entry 2")


@pytest.mark.parametrize("second", ["e. person", "E. PERSON", "E. Person"])
def test_subject_aliases_equal_after_case_folding(tmp_path, second):
    """Two aliases equal after case folding fail naming subject.aliases (Requirement 2.3)."""
    data = _data()
    data["subject"]["aliases"] = ["E. Person", second]
    _reject(data, tmp_path, "subject.aliases", "subject.aliases")


# --- unknown keys (Requirement 2.4) ---------------------------------------------------


@pytest.mark.parametrize("table, key", [
    ("run", "nmae"), ("subject", "alias"), ("window", "finish"), ("sources", "exclude"),
    ("relevance", "min_mention"), ("seeds", "depth"),
])
def test_unknown_key_in_table(tmp_path, table, key):
    """A key a table does not define fails naming the key and its table (Requirement 2.4)."""
    data = _data()
    data[table][key] = 1
    _reject(data, tmp_path, f"{table}.{key}", repr(key), f"[{table}]")


@pytest.mark.parametrize("table, key", [
    ("collect", "max_page_per_source"), ("report", "max_finding"),
    ("language", "loaded"), ("primary", "domain"), ("link_list", "file"),
])
def test_unknown_key_in_optional_table(tmp_path, table, key):
    """A misspelt key in an optional table fails naming the key and its table (Requirement 2.4)."""
    data = _data()
    data[table] = {key: 1}
    _reject(data, tmp_path, f"{table}.{key}", repr(key), f"[{table}]")


def test_unknown_key_in_nested_and_array_tables(tmp_path):
    """Unknown keys in [model.http], [[statements]] and [[cited_sources]] are named with their table (Requirement 2.4)."""
    data = _data()
    data["model"] = {"provider": "http", "http": {"base_url": "http://127.0.0.1:1/v1", "model": "m", "temprature": 0}}
    _reject(data, tmp_path, "model.http.temprature", "'temprature'", "[model.http]")

    data = _data()
    data["statements"][0]["pattern"] = ["x y"]
    _reject(data, tmp_path, "statements[0].pattern", "'pattern'", "[statements[0]]")

    data = _data()
    data["cited_sources"][0]["domain"] = ["example.org"]
    _reject(data, tmp_path, "cited_sources[0].domain", "'domain'", "[cited_sources[0]]")


def test_unknown_top_level_table(tmp_path):
    """A table the configuration does not define fails naming it (Requirement 2.4)."""
    data = _data()
    data["robots"] = {"ignore": True}
    _reject(data, tmp_path, "robots", "'robots'")


def test_excerpts_table_is_refused(tmp_path):
    """An [excerpts] table, which earlier versions used for the excerpt cap, fails with USAGE naming it."""
    data = _data()
    data["excerpts"] = {"max_words": 25}
    _reject(data, tmp_path, "excerpts", "'excerpts'")


@pytest.mark.parametrize("value", [0, -3, 2.5, "60", True])
def test_report_summary_words_must_be_a_whole_number_of_at_least_1(tmp_path, value):
    """report.summary_words must be a whole number of at least 1."""
    data = _data()
    data["report"] = {"summary_words": value}
    _reject(data, tmp_path, "report.summary_words", "report.summary_words")


def test_report_summary_words_default_and_value(tmp_path):
    """report.summary_words defaults to 60 and takes a whole number of at least 1."""
    assert parse_run_config(_data(), base_dir=tmp_path, adapters=ADAPTERS).report.summary_words == 60
    data = _data()
    data["report"] = {"summary_words": 1}
    assert parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS).report.summary_words == 1


def test_unknown_adapter_key_is_named_with_its_table(tmp_path):
    """An [adapter] key the adapter's settings check does not define fails naming the key and [adapter] (Requirements 2.4, 2.7)."""
    data = _data()
    data["adapter"] = {"foo": 1}
    _reject(data, tmp_path, "adapter", "'foo'", "[adapter]")


# --- adapter (Requirements 2.5, 2.7, 2.13) --------------------------------------------


def test_unregistered_adapter_is_named(tmp_path):
    """A run.adapter with no registered adapter fails naming the value (Requirement 2.5)."""
    data = _data()
    data["run"]["adapter"] = "blogs"
    _reject(data, tmp_path, "run.adapter", "'blogs'")


class _RecordingAdapter:
    domain = "news"

    def __init__(self, problems):
        self.problems = problems
        self.seen = None

    def check_settings(self, raw):
        self.seen = dict(raw)
        return list(self.problems)


def test_adapter_table_goes_to_the_named_adapters_check(tmp_path):
    """The [adapter] table is passed to the settings check of the adapter in run.adapter (Requirement 2.7)."""
    adapter = _RecordingAdapter([])
    data = _data()
    data["adapter"] = {"region": "uk", "limit": 3}
    config = parse_run_config(data, base_dir=tmp_path, adapters={"news": adapter}.get)
    assert adapter.seen == {"region": "uk", "limit": 3}
    assert dict(config.adapter_settings) == {"region": "uk", "limit": 3}


def test_every_adapter_problem_is_listed(tmp_path):
    """Problems reported by the adapter's settings check all appear in the USAGE message (Requirement 2.13)."""
    problems = ["region must be a string", "limit must be at least 1", "unknown key 'x' in table [adapter]"]
    data = _data()
    data["adapter"] = {"region": 1, "limit": 0, "x": True}
    with pytest.raises(UsageError) as info:
        parse_run_config(data, base_dir=tmp_path, adapters={"news": _RecordingAdapter(problems)}.get)
    assert exit_code_for(info.value) == ExitCode.USAGE
    assert info.value.field == "adapter"
    for problem in problems:
        assert problem in info.value.message


# --- cited sources (Requirement 2.8) --------------------------------------------------


def test_cited_sources_duplicate_key(tmp_path):
    """Two cited_sources entries with one key fail naming the key (Requirement 2.8)."""
    data = _data()
    data["cited_sources"].append({"key": "exampleagency", "name": "Another", "kind": "company"})
    _reject(data, tmp_path, "cited_sources[1].key", "'exampleagency'")


def test_cited_sources_key_equals_included_source(tmp_path):
    """A cited_sources key equal to a key in sources.include fails naming the key (Requirement 2.8)."""
    data = _data()
    data["cited_sources"][0]["key"] = "examplewire"
    _reject(data, tmp_path, "cited_sources[0].key", "'examplewire'", "sources.include")


# --- api_key_env (Requirement 2.9) ----------------------------------------------------


def _with_api_key_env(value):
    data = _data()
    data["model"] = {"provider": "http",
                     "http": {"base_url": "http://127.0.0.1:1/v1", "model": "m", "api_key_env": value}}
    return data


@pytest.mark.parametrize("secret", [
    "sk-test-not-a-real-key-0001",
    "sk_live_FAKEFAKEFAKE0002",
    "ghp_FAKEFAKEFAKEFAKE0003",
    "AKIAFAKEFAKEFAKE0004",
    "xoxb-0005-fake",
    "hf_FAKEFAKEFAKE0006",
    "Bearer FAKE.TOKEN.0007",
    "0008fakefakefakefake",
])
def test_key_like_api_key_env_is_refused_and_never_echoed(tmp_path, secret, capsys):
    """A literal key in model.http.api_key_env fails naming the field, and no message or output holds the value (Requirement 2.9)."""
    exc = _reject(_with_api_key_env(secret), tmp_path, "model.http.api_key_env", "model.http.api_key_env")
    for text in (exc.message, str(exc), repr(exc), repr(exc.args)):
        assert secret not in text
    out = capsys.readouterr()
    assert secret not in out.out
    assert secret not in out.err


def test_key_like_api_key_env_is_not_echoed_from_a_file(tmp_path, capsys):
    """Loading run.toml with a literal key fails without the key in the error or in printed output (Requirement 2.9)."""
    from tracehound.config import load_run_config

    secret = "sk-proj-FAKEFAKEFAKEFAKE0009"
    text = VALID_NEWS + (
        f'\n[model]\nprovider = "http"\n[model.http]\nbase_url = "http://127.0.0.1:1/v1"\n'
        f'model = "m"\napi_key_env = "{secret}"\n'
    )
    path = tmp_path / "run.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(UsageError) as info:
        load_run_config(path, adapters=ADAPTERS)
    assert info.value.field == "model.http.api_key_env"
    assert secret not in str(info.value)
    assert info.value.__cause__ is None or secret not in str(info.value.__cause__)
    out = capsys.readouterr()
    assert secret not in out.out + out.err


@pytest.mark.parametrize("host, ok", [("127.0.0.1", True), ("[::1]", True), ("localhost", True),
                                      ("api.example.test", False), ("10.0.0.5", False)])
def test_unpaid_http_provider_must_be_local(tmp_path, host, ok):
    """`[model.http] paid = false` is accepted only for a loopback base_url; any other host fails naming
    model.http.paid (Requirements 2.4, 20.10)."""
    from tracehound.config import load_run_config

    text = VALID_NEWS + (f'\n[model]\nprovider = "http"\n[model.http]\nbase_url = "http://{host}:8000/v1"\n'
                         'model = "m"\npaid = false\n')
    path = tmp_path / "run.toml"
    path.write_text(text, encoding="utf-8")
    if ok:
        assert load_run_config(path, adapters=ADAPTERS).model.http.paid is False
    else:
        with pytest.raises(UsageError) as info:
            load_run_config(path, adapters=ADAPTERS)
        assert info.value.field == "model.http.paid" and "model.http.paid" in info.value.message


@pytest.mark.parametrize("name, expected", [("TRACEHOUND_API_KEY", "TRACEHOUND_API_KEY"),
                                            ("MY_PROVIDER_KEY", "MY_PROVIDER_KEY"), ("", None)])
def test_variable_name_in_api_key_env_is_accepted(tmp_path, name, expected):
    """A plain environment variable name is kept, and an empty value means no key (Requirement 2.9)."""
    config = parse_run_config(_with_api_key_env(name), base_dir=tmp_path, adapters=ADAPTERS)
    assert config.model.http.api_key_env == expected


# --- seeds (Requirement 46.6) ---------------------------------------------------------


@pytest.mark.parametrize("seed", [
    "ftp://www.examplenews.co.uk/a", "www.examplenews.co.uk/a", "/news/a", "https://", "http:///path",
    "mailto:desk@example.org", "",
])
def test_seed_that_is_not_an_absolute_http_url(tmp_path, seed):
    """A seed without scheme http or https and a non-empty host fails naming seeds.urls and the rule (Requirement 46.6)."""
    data = _data()
    data["seeds"]["urls"] = ["https://www.examplenews.co.uk/news/ok-1", seed]
    _reject(data, tmp_path, "seeds.urls", "seeds.urls", "http or https", repr(seed))


def test_first_invalid_seed_is_named(tmp_path):
    """With several invalid seeds, the first one is named (Requirement 46.6)."""
    data = _data()
    data["seeds"]["urls"] = ["ftp://first.example/a", "ftp://second.example/b"]
    exc = _reject(data, tmp_path, "seeds.urls", "ftp://first.example/a")
    assert "second.example" not in exc.message


def test_seed_that_is_not_a_string(tmp_path):
    """A seed that is not a string fails naming seeds.urls (Requirement 46.6)."""
    data = _data()
    data["seeds"]["urls"] = [42]
    _reject(data, tmp_path, "seeds.urls", "seeds.urls")


@pytest.mark.parametrize("key, value, rule", [
    ("follow_depth", -1, "0 to 3"), ("follow_depth", 4, "0 to 3"), ("follow_depth", 1.5, "0 to 3"),
    ("follow_depth", True, "0 to 3"), ("follow_depth", "2", "0 to 3"),
    ("max_links_per_document", 0, "1 to 100"), ("max_links_per_document", 101, "1 to 100"),
    ("max_upstream_pages", -1, "0 to 1,000"), ("max_upstream_pages", 1001, "0 to 1,000"),
])
def test_seed_setting_out_of_range(tmp_path, key, value, rule):
    """A seed setting outside its whole-number range fails naming the setting and the rule (Requirement 46.6)."""
    data = _data()
    data["seeds"][key] = value
    _reject(data, tmp_path, f"seeds.{key}", f"seeds.{key}", rule)


@pytest.mark.parametrize("key, value", [
    ("follow_depth", 0), ("follow_depth", 3), ("max_links_per_document", 1), ("max_links_per_document", 100),
    ("max_upstream_pages", 0), ("max_upstream_pages", 1000),
])
def test_seed_setting_range_ends_are_accepted(tmp_path, key, value):
    """The ends of each seed setting's range are accepted (Requirement 46.6)."""
    data = _data()
    data["seeds"][key] = value
    config = parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS)
    assert getattr(config.seeds, key) == value


def test_seeds_table_refused_for_papers(tmp_path):
    """[seeds] is accepted for the news adapter only; papers seeds go in [adapter] (Requirement 46.6, design Component 1.2)."""
    data = _data()
    data["run"]["adapter"] = "papers"
    _reject(data, tmp_path, "seeds", "[adapter]")


# --- link list (Requirement 43.6) -----------------------------------------------------


def _with_link_list(path_value, add_missing=None):
    data = _data()
    data["link_list"] = {"path": path_value}
    if add_missing is not None:
        data["link_list"]["add_missing"] = add_missing
    return data


def test_link_list_missing_file(tmp_path):
    """A link list path that does not exist fails naming the path and the problem (Requirement 43.6)."""
    _reject(_with_link_list("nope.txt"), tmp_path, "link_list.path", "nope.txt", "does not exist")


def test_link_list_is_a_directory(tmp_path):
    """A link list path that is a folder fails naming the path (Requirement 43.6)."""
    (tmp_path / "links").mkdir()
    _reject(_with_link_list("links"), tmp_path, "link_list.path", "links", "not a file")


def test_link_list_not_utf8(tmp_path):
    """A link list that is not valid UTF-8 fails naming the path and the problem (Requirement 43.6)."""
    (tmp_path / "links.txt").write_bytes(b"https://example.org/\xff\xfe\n")
    _reject(_with_link_list("links.txt"), tmp_path, "link_list.path", "links.txt", "not valid UTF-8")


def test_link_list_csv_without_url_column(tmp_path):
    """A .csv link list without a url column fails naming the path and the problem (Requirement 43.6)."""
    (tmp_path / "links.csv").write_text("link,date\nhttps://example.org/a,2025-03-02\n", encoding="utf-8")
    _reject(_with_link_list("links.csv"), tmp_path, "link_list.path", "links.csv", "url column")


@pytest.mark.parametrize("name, body", [
    ("links.txt", "# coverage\nhttps://example.org/a\n\n"),
    ("links.csv", "\ufeffURL , date,source\nhttps://example.org/a,2025-03-02,examplewire\n"),
])
def test_readable_link_list_is_accepted_relative_to_the_config(tmp_path, name, body):
    """A readable UTF-8 text or CSV link list with a url column is accepted, found relative to run.toml (Requirement 43.6)."""
    (tmp_path / name).write_text(body, encoding="utf-8")
    config = parse_run_config(_with_link_list(name, True), base_dir=tmp_path, adapters=ADAPTERS)
    assert config.link_list.add_missing is True
    assert str(config.link_list.path) == name


def test_add_missing_needs_a_path(tmp_path):
    """link_list.add_missing without a path fails naming the field (Requirement 43.6, design Component 1.2)."""
    data = _data()
    data["link_list"] = {"add_missing": True}
    _reject(data, tmp_path, "link_list.add_missing", "link_list.path")


# --- statements (Requirement 41.5) ----------------------------------------------------


def _with_second_statement(**changes):
    data = _data()
    entry = {"key": "second_one", "label": "Second statement", "date": datetime.date(2025, 3, 20),
             "patterns": ["second phrase"]}
    entry.update(changes)
    data["statements"].append({k: v for k, v in entry.items() if v is not None})
    return data


@pytest.mark.parametrize("key", ["A", "a", "Upper_case", "has-dash", "has space", "x" * 33, "é_key"])
def test_statement_key_pattern(tmp_path, key):
    """A statement key that does not match ^[a-z0-9_]{2,32}$ fails naming the entry and the rule (Requirement 41.5)."""
    _reject(_with_second_statement(key=key), tmp_path, "statements[1].key", "statements entry 2", "^[a-z0-9_]{2,32}$")


def test_statement_key_duplicate(tmp_path):
    """A statement key used by another entry fails naming the entry and the rule (Requirement 41.5)."""
    _reject(_with_second_statement(key="agency_statement"), tmp_path, "statements[1].key",
            "statements entry 2", "duplicates")


@pytest.mark.parametrize("date", [datetime.date(2025, 2, 28), datetime.date(2025, 4, 1)])
def test_statement_date_outside_window(tmp_path, date):
    """A statement date outside the window fails naming the entry and the rule (Requirement 41.5)."""
    _reject(_with_second_statement(date=date), tmp_path, "statements[1].date", "statements entry 2", "within the window")


def test_statement_date_missing(tmp_path):
    """A statement without a date fails naming the entry's date field (Requirement 41.5)."""
    data = _with_second_statement()
    del data["statements"][1]["date"]
    _reject(data, tmp_path, "statements[1].date", "statements[1].date")


def test_statement_without_primary_url_or_pattern(tmp_path):
    """A statement with neither a primary_url nor a pattern fails naming the entry and the rule (Requirement 41.5)."""
    _reject(_with_second_statement(patterns=[]), tmp_path, "statements[1]", "statements entry 2", "primary_url")


def test_statement_with_primary_url_only_is_accepted(tmp_path):
    """A statement with a primary_url and no pattern is accepted (Requirement 41.5)."""
    data = _with_second_statement(patterns=None, primary_url="https://agency.example.org/statement")
    config = parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS)
    assert config.statements[1].primary_url == "https://agency.example.org/statement"
    assert config.statements[1].patterns == ()


@pytest.mark.parametrize("pattern", ["x", "", "y" * 121, 7])
def test_statement_pattern_length(tmp_path, pattern):
    """A pattern shorter than 2 or longer than 120 characters fails naming the entry and the rule (Requirement 41.5)."""
    _reject(_with_second_statement(patterns=["ok phrase", pattern]), tmp_path, "statements[1].patterns",
            "statements entry 2", "pattern 2", "2 to 120")


@pytest.mark.parametrize("pattern", ["ab", "z" * 120, "a.b (c)*"])
def test_statement_pattern_length_ends_are_accepted(tmp_path, pattern):
    """Patterns of 2 and 120 characters, and phrases with regex characters, are accepted (Requirement 41.5)."""
    config = parse_run_config(_with_second_statement(patterns=[pattern]), base_dir=tmp_path, adapters=ADAPTERS)
    assert config.statements[1].patterns == (pattern,)


def test_first_failing_statement_is_named(tmp_path):
    """When two entries fail, the first one is reported (Requirement 41.5)."""
    data = _with_second_statement(key="B")
    data["statements"][0]["key"] = "A"
    _reject(data, tmp_path, "statements[0].key", "statements entry 1")


# --- [sources] dir (Requirements 2.16, 2.17, 2.18) -----------------------------------


def test_sources_dir_relative_is_resolved_against_the_file_folder(tmp_path):
    """A relative [sources] dir is read from the folder holding the TOML file and kept absolute (Requirement 2.16)."""
    data = _data()
    data["sources"]["dir"] = "profiles/news"
    config = parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS)
    assert config.sources.include == ("examplewire",)
    assert config.sources.dir == tmp_path / "profiles" / "news"
    assert config.sources.dir.is_absolute()


def test_sources_dir_absolute_is_kept(tmp_path):
    """An absolute [sources] dir is kept as written (Requirement 2.16)."""
    data = _data()
    data["sources"]["dir"] = str(tmp_path / "elsewhere")
    config = parse_run_config(data, base_dir=tmp_path / "unused", adapters=ADAPTERS)
    assert config.sources.dir == tmp_path / "elsewhere"


def test_sources_dir_absent_uses_the_given_folder_against_the_working_folder(tmp_path, monkeypatch):
    """Without [sources] dir, the folder given by the caller (the --sources-dir value) is resolved against
    the working folder, and ./sources is the default (Requirement 2.16)."""
    monkeypatch.chdir(tmp_path)
    data = _data()
    assert parse_run_config(data, base_dir=tmp_path / "cfg", adapters=ADAPTERS).sources.dir == tmp_path / "sources"
    config = parse_run_config(data, base_dir=tmp_path / "cfg", adapters=ADAPTERS, sources_dir=Path("mine"))
    assert config.sources.dir == tmp_path / "mine"


@pytest.mark.parametrize("value", ["", "   ", 3, ["a"]])
def test_sources_dir_must_be_a_non_empty_string(tmp_path, value):
    """[sources] dir that is not a non-empty string fails with USAGE naming sources.dir (Requirement 2.16)."""
    data = _data()
    data["sources"]["dir"] = value
    _reject(data, tmp_path, "sources.dir")


def test_check_run_sources_refuses_a_missing_folder(tmp_path):
    """A profiles folder that does not exist, or is a file, exits USAGE naming the folder (Requirement 2.18)."""
    from tracehound.config import check_run_sources

    (tmp_path / "file").write_text("x", encoding="utf-8")
    for name in ("nowhere", "file"):
        data = _data()
        data["sources"]["dir"] = name
        config = parse_run_config(data, base_dir=tmp_path, adapters=ADAPTERS)
        with pytest.raises(UsageError) as info:
            check_run_sources(config, adapters=ADAPTERS)
        assert exit_code_for(info.value) == ExitCode.USAGE
        assert info.value.field == "sources.dir"
        assert str(tmp_path / name) in info.value.message
