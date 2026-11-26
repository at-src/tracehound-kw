"""Unit tests for the source profile loader and the ``sources`` subcommand.

A stub adapter stands in for the adapter registry, which these tests never use.
Every profile is synthetic, with invented names and ``.test`` domains.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from tracehound.errors import ExitCode, UsageError
from tracehound.profiles import (
    DEFAULT_MIN_INTERVAL_SECONDS,
    check_included,
    check_profile,
    check_profiles,
    load_profiles,
    sources_command,
)
from tracehound.cli import main

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "sources"
SECRET = "sk-THISISNOTAREALKEY0123456789"


class StubAdapter:
    """An adapter whose profile check requires ``kind`` to be one of two values and records its calls."""

    def __init__(self, domain: str = "stub") -> None:
        self.domain = domain
        self.calls: list[tuple[dict, Path]] = []

    def check_profile(self, raw, path):
        self.calls.append((dict(raw), path))
        if raw.get("kind") not in ("news service", "newspaper"):
            return ["kind: must be news service or newspaper"]
        return []


@pytest.fixture
def stub():
    return StubAdapter()


@pytest.fixture
def other():
    return StubAdapter("other")


@pytest.fixture
def lookup(stub, other):
    adapters = {"stub": stub, "other": other}
    return adapters.get


@pytest.fixture
def folder(tmp_path):
    directory = tmp_path / "sources"
    shutil.copytree(FIXTURES, directory)
    return directory


def _write(directory: Path, stem: str, text: str) -> Path:
    path = directory / f"{stem}.toml"
    path.write_text(text, encoding="utf-8")
    return path


VALID = """\
key = "{key}"
name = "Demo Post"
adapter = "{adapter}"
kind = "newspaper"
domains = ["{key}.test"]

[access]
status = "open"
"""


def _fields(problems):
    return [(p.file, p.field) for p in problems]


# --- loading ----------------------------------------------------------------


def test_valid_profiles_load_with_shared_fields(folder, lookup):
    """Valid profiles load by key with the shared fields and the adapter's part kept apart (Requirement 14.1)."""
    profiles = load_profiles(folder, adapters=lookup)

    assert sorted(profiles) == ["examplewire", "sampletimes"]
    wire = profiles["examplewire"]
    assert wire.name == "Example Wire"
    assert wire.adapter == "stub"
    assert wire.domains == ("examplewire.test", "www.examplewire.test")
    assert wire.access.status == "open"
    assert wire.access.min_interval_seconds == 3.0
    assert wire.adapter_section == {"discovery": {"rss": ["https://www.examplewire.test/rss.xml"]}}


def test_min_interval_defaults_to_two_seconds(folder, lookup):
    """A profile without min_interval_seconds is accepted with 2.0 seconds (Requirement 14.7)."""
    profile = load_profiles(folder, adapters=lookup)["sampletimes"]

    assert profile.access.min_interval_seconds == DEFAULT_MIN_INTERVAL_SECONDS == 2.0


def test_missing_folder_gives_no_profiles(tmp_path, lookup):
    """A missing sources folder gives no profiles rather than an error (Requirement 14.1)."""
    assert check_profiles(tmp_path / "nowhere", adapters=lookup) == {}


# --- shared checks ----------------------------------------------------------


def test_every_shared_problem_is_reported_with_file_and_field(folder, lookup):
    """Each failed shared check is one problem naming the file and field, not only the first (Requirements 14.2, 14.6)."""
    _write(folder, "badone", """\
key = "Bad-One"
name = "Bad One"
adapter = "stub"
kind = "newspaper"
domains = ["examplewire.test"]

[access]
status = "closed"
min_interval_seconds = 0.5
""")

    problems = check_profile(folder / "badone.toml", adapters=lookup)

    file = (folder / "badone.toml").as_posix()
    assert _fields(problems) == [
        (file, "key"),                         # does not match the pattern
        (file, "key"),                         # does not equal the file name
        (file, "domains"),                     # also listed by examplewire
        (file, "access.status"),
        (file, "access.min_interval_seconds"),
    ]
    assert "examplewire.toml" in problems[2].message


def test_key_with_trailing_newline_fails_the_pattern(folder, lookup):
    """A key ending in a newline does not match ^[a-z0-9_]{2,32}$ and is reported as such, besides
    differing from the file name (Requirements 14.2, 14.6)."""
    _write(folder, "newline", VALID.format(key="newline\\n", adapter="stub"))

    messages = [p.message for p in check_profile(folder / "newline.toml", adapters=lookup) if p.field == "key"]

    assert len(messages) == 2
    assert "must match" in messages[0] and "must equal the file name" in messages[1]


def test_required_fields_are_named(folder, lookup):
    """A profile missing its shared fields names each missing field (Requirements 14.2, 14.6)."""
    _write(folder, "empty", 'region = "nowhere"\n')

    fields = [p.field for p in check_profile(folder / "empty.toml", adapters=lookup)]

    assert fields == ["key", "name", "adapter", "kind", "access.status"]


def test_rejected_profile_leaves_others_unchanged(folder, lookup):
    """A rejected profile does not change another profile's result (Requirement 14.6)."""
    before = check_profiles(folder, adapters=lookup)
    _write(folder, "broken", "key = [unclosed\n")

    after = check_profiles(folder, adapters=lookup)

    assert not after["broken"].ok
    assert after["broken"].problems[0].field == ""
    assert "not valid TOML" in after["broken"].problems[0].message
    assert after["examplewire"] == before["examplewire"]
    assert after["sampletimes"] == before["sampletimes"]
    assert "broken" not in load_profiles(folder, adapters=lookup)


@pytest.mark.parametrize("key_name", ["token", "Password", "api_key", "session_cookie", "AUTH_TOKEN"])
def test_credential_like_key_is_refused_without_its_value(folder, lookup, stub, key_name):
    """A key named like a credential, in any table, rejects the file; the value is never shown (Requirement 14.4)."""
    text = VALID.format(key="leaky", adapter="stub") + f'\n[extraction]\n{key_name} = "{SECRET}"\n'
    _write(folder, "leaky", text)

    check = check_profiles(folder, adapters=lookup)["leaky"]

    assert not check.ok
    assert [p.field for p in check.problems] == [f"extraction.{key_name}"]
    assert check.problems[0].file.endswith("leaky.toml")
    assert all(SECRET not in str(p) for p in check.problems)
    # The adapter never sees the value either.
    assert SECRET not in repr(stub.calls)


# --- the adapter check ------------------------------------------------------


def test_profile_goes_to_its_own_adapter_only(folder, lookup, stub, other):
    """The shared checks are followed by the named adapter's check only (Requirement 14.5)."""
    _write(folder, "elsewhere", VALID.format(key="elsewhere", adapter="other"))

    check_profiles(folder, adapters=lookup)

    assert sorted(path.stem for _, path in stub.calls) == ["examplewire", "sampletimes"]
    assert [path.stem for _, path in other.calls] == ["elsewhere"]


def test_unregistered_adapter_is_a_problem_naming_profile_and_adapter(folder, lookup, stub, other):
    """An adapter name with no registered adapter is a problem, and no adapter check runs (Requirement 14.5)."""
    _write(folder, "orphan", VALID.format(key="orphan", adapter="nosuch"))

    check = check_profiles(folder, adapters=lookup)["orphan"]

    assert [(p.file, p.field) for p in check.problems] == [((folder / "orphan.toml").as_posix(), "adapter")]
    assert "'nosuch'" in check.problems[0].message
    assert all(path.stem != "orphan" for _, path in stub.calls + other.calls)


def test_adapter_problems_carry_their_field(folder, lookup):
    """Problems from the adapter's check are reported with the file and the field they name (Requirement 14.6)."""
    _write(folder, "oddkind", VALID.format(key="oddkind", adapter="stub").replace("newspaper", "podcast"))

    problems = check_profile(folder / "oddkind.toml", adapters=lookup)

    assert [(p.field, p.message) for p in problems] == [("kind", "must be news service or newspaper")]


# --- sources.include against run.adapter ------------------------------------


def test_included_profile_for_another_adapter_names_both(folder, lookup):
    """An included profile whose adapter differs from run.adapter names the profile and both adapters (Requirement 2.6)."""
    _write(folder, "elsewhere", VALID.format(key="elsewhere", adapter="other"))
    checks = check_profiles(folder, adapters=lookup)

    with pytest.raises(UsageError) as caught:
        check_included(["examplewire", "elsewhere"], "stub", checks)

    assert caught.value.field == "sources.include"
    message = caught.value.message
    assert "'elsewhere'" in message and "'other'" in message and "'stub'" in message


def test_included_key_missing_or_rejected_is_named(folder, lookup):
    """An included key naming no profile, or a rejected one, is refused naming the key (Requirement 2.14)."""
    _write(folder, "orphan", VALID.format(key="orphan", adapter="stub").replace('status = "open"', 'status = "shut"'))
    checks = check_profiles(folder, adapters=lookup)

    check_included(["examplewire", "sampletimes"], "stub", checks)
    for key in ("absent", "orphan"):
        with pytest.raises(UsageError) as caught:
            check_included([key], "stub", checks)
        assert f"'{key}'" in caught.value.message


def test_included_key_missing_names_the_profiles_folder(folder, lookup):
    """A missing included key is reported with the run's actual profiles folder, not a fixed name (Requirement 2.14)."""
    elsewhere = folder.rename(folder.parent / "profiles-elsewhere")
    checks = check_profiles(elsewhere, adapters=lookup)

    with pytest.raises(UsageError) as caught:
        check_included(["absent"], "stub", checks, directory=elsewhere)

    assert str(elsewhere) in caught.value.message
    assert "sources" not in caught.value.message.replace("sources.include", "")


# --- the `sources` subcommand -----------------------------------------------


def _run(capsys, folder, lookup, *argv):
    commands = {"sources": sources_command(folder, adapters=lookup)}
    code = main(["--json", "sources", *argv], commands=commands)
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["exit_code"] == code
    return code, envelope


def test_sources_lists_profiles(capsys, folder, lookup):
    """`tracehound sources` lists every profile (Requirement 14.1)."""
    code, envelope = _run(capsys, folder, lookup)

    assert code == ExitCode.OK
    assert [r["key"] for r in envelope["result"]["profiles"]] == ["examplewire", "sampletimes"]
    assert envelope["result"]["profiles"][0]["name"] == "Example Wire"


def test_sources_adapter_filter(capsys, folder, lookup):
    """`--adapter` lists only profiles for that adapter (Requirement 1.13)."""
    _write(folder, "elsewhere", VALID.format(key="elsewhere", adapter="other"))

    _, envelope = _run(capsys, folder, lookup, "--adapter", "other")

    assert [r["key"] for r in envelope["result"]["profiles"]] == ["elsewhere"]


def test_check_all_passes_with_ok(capsys, folder, lookup):
    """`sources --check` exits OK when every profile passes (Requirement 1.13)."""
    code, envelope = _run(capsys, folder, lookup, "--check")

    assert code == ExitCode.OK
    assert envelope["result"]["problems"] == []
    assert [c["key"] for c in envelope["result"]["checked"]] == ["examplewire", "sampletimes"]


def test_check_reports_every_problem_and_exits_usage(capsys, folder, lookup):
    """`sources --check` lists each problem with file and field and exits USAGE (Requirements 1.13, 14.6)."""
    _write(folder, "badone", VALID.format(key="badone", adapter="stub").replace('"open"', '"shut"')
           .replace("newspaper", "podcast"))

    code, envelope = _run(capsys, folder, lookup, "--check")

    assert code == ExitCode.USAGE
    problems = envelope["result"]["problems"]
    assert [(p["file"].rsplit("/", 1)[-1], p["field"]) for p in problems] == [
        ("badone.toml", "access.status"), ("badone.toml", "kind")]
    assert len(envelope["errors"]) == 2
    assert all("badone.toml" in e["message"] for e in envelope["errors"])


def test_check_one_key_checks_only_that_profile(capsys, folder, lookup):
    """`sources --check <key>` checks the named profile only (Requirement 1.13)."""
    _write(folder, "badone", VALID.format(key="badone", adapter="stub").replace('"open"', '"shut"'))

    code, envelope = _run(capsys, folder, lookup, "--check", "examplewire")
    assert code == ExitCode.OK
    assert [c["key"] for c in envelope["result"]["checked"]] == ["examplewire"]

    code, _ = _run(capsys, folder, lookup, "--check", "badone")
    assert code == ExitCode.USAGE


def test_check_unknown_key_exits_usage(capsys, folder, lookup):
    """`sources --check <key>` for a key with no profile exits USAGE naming the key (Requirement 1.13)."""
    code, envelope = _run(capsys, folder, lookup, "--check", "nosuch")

    assert code == ExitCode.USAGE
    assert "'nosuch'" in envelope["errors"][0]["message"]


def test_check_never_prints_a_credential_value(capsys, folder, lookup):
    """No output of `sources --check` contains a credential-like key's value (Requirement 14.4)."""
    _write(folder, "leaky", VALID.format(key="leaky", adapter="stub") + f'api_token = "{SECRET}"\n')
    commands = {"sources": sources_command(folder, adapters=lookup)}

    for argv in (["--json", "sources", "--check"], ["sources", "--check"], ["sources"]):
        main(argv, commands=commands)
        captured = capsys.readouterr()
        assert SECRET not in captured.out and SECRET not in captured.err
        assert "access.api_token" in captured.out + captured.err or argv == ["sources"]


def test_sources_is_a_registered_subcommand():
    """`sources` is among the built-in subcommands (Requirement 1.1)."""
    from tracehound.cli import registered_commands

    assert "sources" in registered_commands()
    assert "tracehound.profiles" in sys.modules


def test_sources_reads_only_the_sources_dir_folder(capsys, folder, lookup, tmp_path, monkeypatch):
    """`tracehound sources` reads profiles only from --sources-dir, given before or after the
    subcommand, and from ./sources when it is not given (Requirements 1.1, 14.8)."""
    commands = {"sources": sources_command(adapters=lookup)}
    work = tmp_path / "work"
    (work / "sources").mkdir(parents=True)
    _write(work / "sources", "localdesk", VALID.format(key="localdesk", adapter="stub"))
    monkeypatch.chdir(work)

    for argv in (["--json", "--sources-dir", str(folder), "sources"],
                 ["--json", "sources", "--sources-dir", str(folder)]):
        code = main(argv, commands=commands)
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.OK
        assert [r["key"] for r in envelope["result"]["profiles"]] == ["examplewire", "sampletimes"]

    code = main(["--json", "sources"], commands=commands)
    envelope = json.loads(capsys.readouterr().out)
    assert code == ExitCode.OK
    assert [r["key"] for r in envelope["result"]["profiles"]] == ["localdesk"]


def test_sources_with_a_missing_folder_exits_usage(capsys, lookup, tmp_path):
    """`tracehound sources` with --sources-dir naming no folder exits USAGE naming the folder (Requirement 2.18)."""
    commands = {"sources": sources_command(adapters=lookup)}
    missing = tmp_path / "nowhere"

    for extra in ([], ["--check"]):
        code = main(["--json", "--sources-dir", str(missing), "sources", *extra], commands=commands)
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.USAGE
        assert str(missing) in envelope["errors"][0]["message"]
