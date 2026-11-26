"""Unit tests for the CLI skeleton: the JSON envelope, stderr logging, stdin and exit codes.

Every test passes its own commands through ``commands=``, so the global
registry is never touched.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tracehound import __version__
from tracehound.cli import Command, CommandResult, main
from tracehound.errors import (
    AwaitingModel,
    ExitCode,
    NotApproved,
    StoreError,
    StoreLocked,
    TracehoundError,
    UsageError,
)

ENVELOPE_KEYS = {"ok", "command", "run", "generation", "exit_code", "result", "warnings", "errors"}


def _command(name, handler, configure=None):
    return Command(name=name, help=f"test command {name}", configure=configure or (lambda parser: None),
                   handler=handler)


def _commands(*commands):
    return {command.name: command for command in commands}


def _with_run(parser):
    parser.add_argument("run")
    parser.add_argument("--limit", type=int)


def _envelope(stdout: str) -> dict:
    """Parse stdout as exactly one JSON object and nothing else."""
    lines = stdout.splitlines()
    assert len(lines) == 1, f"expected one line on stdout, got {stdout!r}"
    value = json.loads(lines[0])
    assert isinstance(value, dict)
    assert set(value) == ENVELOPE_KEYS
    return value


class _NoReadStdin:
    """A stand-in for a closed standard input that fails the test on any read."""

    closed = True

    def _refuse(self, *args, **kwargs):
        raise AssertionError("the CLI read from standard input")

    read = readline = readlines = __iter__ = __next__ = fileno = _refuse

    def isatty(self):
        return False


@pytest.fixture(autouse=True)
def no_stdin(monkeypatch):
    """Every test runs with a standard input that may not be read (Requirement 1.2)."""
    monkeypatch.setattr(sys, "stdin", _NoReadStdin())


# --- The JSON envelope -------------------------------------------------------


def test_json_prints_exactly_one_envelope(capsys):
    """--json prints exactly one JSON object with every envelope field (Requirement 1.3)."""

    def handler(args, ctx):
        return CommandResult(result={"documents": 3}, run=args.run, generation=2, warnings=["slow host"])

    code = main(["--json", "collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    out = capsys.readouterr().out
    envelope = _envelope(out)
    assert code == 0
    assert envelope == {
        "ok": True,
        "command": "collect",
        "run": "demo",
        "generation": 2,
        "exit_code": 0,
        "result": {"documents": 3},
        "warnings": ["slow host"],
        "errors": [],
    }


def test_json_accepted_after_the_subcommand(capsys):
    """--json given after the subcommand name also gives the envelope (Requirement 1.3)."""
    commands = _commands(_command("status", lambda args, ctx: CommandResult(result={"x": 1})))

    code = main(["status", "--json"], commands=commands)

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == 0
    assert envelope["command"] == "status"


def test_json_envelope_for_a_failed_stage(capsys):
    """A failing handler gives one envelope whose exit_code equals the process exit code (Requirement 1.3)."""

    def handler(args, ctx):
        raise UsageError("window end is before start", code="config.window", field="window.end")

    code = main(["--json", "collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == ExitCode.USAGE
    assert envelope["ok"] is False
    assert envelope["command"] == "collect"
    assert envelope["run"] == "demo"
    assert envelope["errors"] == [{"code": "config.window", "message": "window end is before start"}]


def test_json_version_is_wrapped_in_the_envelope(capsys):
    """--version under --json still prints only the envelope (Requirement 1.3)."""
    code = main(["--json", "--version"], commands={})

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == 0
    assert envelope["result"] == {"version": __version__}


def test_json_help_is_wrapped_in_the_envelope(capsys):
    """--help under --json still prints only the envelope (Requirement 1.3)."""
    commands = _commands(_command("status", lambda args, ctx: CommandResult()))

    code = main(["--json", "status", "--help"], commands=commands)

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == 0
    assert envelope["command"] == "status"
    assert "usage:" in envelope["result"]["help"]


def test_plain_version_prints_the_version(capsys):
    """--version without --json prints the plain version line (Requirement 1.3)."""
    code = main(["--version"], commands={})

    assert code == 0
    assert capsys.readouterr().out == f"tracehound {__version__}\n"


# --- Logs on standard error --------------------------------------------------


def test_logs_go_to_stderr_under_json(capsys):
    """Logs and progress go to stderr, so stdout under --json holds only the envelope (Requirement 1.4)."""

    def handler(args, ctx):
        ctx.log.info("fetched 12 pages")
        ctx.log.warning("host slow")
        return CommandResult(result={"pages": 12})

    main(["--json", "collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    captured = capsys.readouterr()
    _envelope(captured.out)
    assert "fetched 12 pages" in captured.err
    assert "host slow" in captured.err
    assert "fetched 12 pages" not in captured.out


def test_logs_go_to_stderr_in_plain_mode(capsys):
    """In plain mode logs and warnings go to stderr and only the result text to stdout (Requirement 1.4)."""

    def handler(args, ctx):
        ctx.log.info("fetched 12 pages")
        return CommandResult(text="12 pages", warnings=["host slow"])

    code = main(["collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "12 pages\n"
    assert "fetched 12 pages" in captured.err
    assert "warning: host slow" in captured.err


def test_plain_mode_errors_go_to_stderr(capsys):
    """In plain mode an error message goes to stderr and stdout stays empty (Requirement 1.4)."""

    def handler(args, ctx):
        raise StoreLocked("demo.rl is held by another process")

    code = main(["collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    captured = capsys.readouterr()
    assert code == ExitCode.LOCKED
    assert captured.out == ""
    assert "demo.rl is held by another process" in captured.err
    assert "store.locked" in captured.err


def test_quiet_keeps_warnings_and_drops_info(capsys):
    """--quiet logs only warnings and errors, still on stderr (Requirement 1.4)."""

    def handler(args, ctx):
        ctx.log.info("progress line")
        ctx.log.warning("warning line")
        return CommandResult()

    main(["--quiet", "--json", "collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    captured = capsys.readouterr()
    _envelope(captured.out)
    assert "progress line" not in captured.err
    assert "warning line" in captured.err


def test_unexpected_exception_traceback_stays_on_stderr(capsys):
    """An unexpected exception is logged to stderr; stdout holds only the envelope (Requirements 1.4, 1.5)."""

    def handler(args, ctx):
        raise RuntimeError("boom")

    code = main(["--json", "collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    captured = capsys.readouterr()
    envelope = _envelope(captured.out)
    assert code == envelope["exit_code"] == ExitCode.ERROR
    assert envelope["errors"] == [{"code": "internal", "message": "RuntimeError: boom"}]
    assert "Traceback" in captured.err
    assert "Traceback" not in captured.out


# --- Exit codes --------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "expected", "error_code"),
    [
        (UsageError("bad value"), ExitCode.USAGE, "usage"),
        (AwaitingModel("2 batches pending"), ExitCode.AWAITING_MODEL, "model.awaiting"),
        (NotApproved("paid call planned"), ExitCode.NOT_APPROVED, "model.not_approved"),
        (StoreLocked("held"), ExitCode.LOCKED, "store.locked"),
        (StoreError("write failed"), ExitCode.ERROR, "store.error"),
        (TracehoundError("failed"), ExitCode.ERROR, "error"),
        (OSError("disk full"), ExitCode.ERROR, "internal"),
    ],
)
def test_raised_exceptions_end_with_documented_exit_codes(capsys, exc, expected, error_code):
    """Each exception raised by a subcommand ends with its documented exit code (Requirement 1.5)."""

    def handler(args, ctx):
        raise exc

    code = main(["--json", "tone", "demo"], commands=_commands(_command("tone", handler, _with_run)))

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == expected
    assert envelope["ok"] is False
    assert [entry["code"] for entry in envelope["errors"]] == [error_code]


def test_partial_result_returns_partial(capsys):
    """A stage finished with failed batches returns PARTIAL, and ok is false (Requirement 1.5)."""

    def handler(args, ctx):
        return CommandResult(result={"failed_batches": 1}, exit_code=ExitCode.PARTIAL,
                             warnings=["1 batch failed"])

    code = main(["--json", "tone", "demo"], commands=_commands(_command("tone", handler, _with_run)))

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == ExitCode.PARTIAL
    assert envelope["ok"] is False


def test_finished_stage_returns_ok(capsys):
    """A finished stage returns OK in plain mode too (Requirement 1.5)."""
    commands = _commands(_command("rank", lambda args, ctx: CommandResult(result={"ranked": 4})))

    code = main(["rank"], commands=commands)

    assert code == ExitCode.OK
    assert json.loads(capsys.readouterr().out) == {"ranked": 4}


# --- Usage errors ------------------------------------------------------------


def test_invalid_argument_exits_usage_before_the_handler_runs(capsys, tmp_path):
    """An invalid argument exits with USAGE, names the field, and runs nothing (Requirement 1.6)."""
    calls = []

    def handler(args, ctx):
        calls.append(args)
        (ctx.runs_dir / args.run).mkdir(parents=True)
        return CommandResult()

    runs_dir = tmp_path / "runs"
    code = main(["--json", "--runs-dir", str(runs_dir), "collect", "demo", "--limit", "many"],
                commands=_commands(_command("collect", handler, _with_run)))

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == ExitCode.USAGE
    assert envelope["command"] == "collect"
    assert envelope["errors"][0]["code"] == "usage.arguments"
    assert "--limit" in envelope["errors"][0]["message"]
    assert "many" in envelope["errors"][0]["message"]
    assert calls == []
    assert not runs_dir.exists()


def test_unknown_option_exits_usage(capsys):
    """An unknown option exits with USAGE and one envelope (Requirement 1.6)."""
    commands = _commands(_command("status", lambda args, ctx: CommandResult()))

    code = main(["--json", "status", "--no-such-option"], commands=commands)

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == ExitCode.USAGE
    assert "--no-such-option" in envelope["errors"][0]["message"]


def test_unknown_subcommand_exits_usage(capsys):
    """An unknown subcommand exits with USAGE (Requirement 1.6)."""
    code = main(["--json", "frobnicate"], commands=_commands(_command("status", lambda a, c: CommandResult())))

    envelope = _envelope(capsys.readouterr().out)
    assert code == envelope["exit_code"] == ExitCode.USAGE
    assert envelope["command"] == ""


def test_missing_subcommand_exits_usage(capsys):
    """No subcommand exits with USAGE, in JSON and plain mode (Requirement 1.6)."""
    commands = _commands(_command("status", lambda args, ctx: CommandResult()))

    assert main(["--json"], commands=commands) == ExitCode.USAGE
    envelope = _envelope(capsys.readouterr().out)
    assert envelope["errors"][0]["code"] == "usage.arguments"

    assert main([], commands=commands) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "subcommand is required" in captured.err


def test_usage_error_from_configuration_names_the_field(capsys):
    """A configuration usage error reports the field's code and the rule it failed (Requirement 1.6)."""

    def handler(args, ctx):
        raise UsageError("window.start must be an ISO date", code="config.window", field="window.start")

    code = main(["--json", "collect", "demo"], commands=_commands(_command("collect", handler, _with_run)))

    envelope = _envelope(capsys.readouterr().out)
    assert code == ExitCode.USAGE
    assert envelope["errors"] == [{"code": "config.window", "message": "window.start must be an ISO date"}]


# --- Standard input ----------------------------------------------------------


def test_cli_never_reads_stdin(capsys):
    """A full run, a usage error and --help all finish without touching stdin (Requirement 1.2)."""
    commands = _commands(_command("collect", lambda args, ctx: CommandResult(run=args.run), _with_run))

    assert main(["--json", "collect", "demo"], commands=commands) == 0
    assert main(["--json", "collect"], commands=commands) == ExitCode.USAGE
    assert main(["collect", "--help"], commands=commands) == 0
    capsys.readouterr()


_CHILD = textwrap.dedent(
    """
    import sys
    from tracehound.cli import Command, CommandResult, main

    def handler(args, ctx):
        ctx.log.info("working")
        return CommandResult(result={"done": True})

    commands = {"status": Command("status", "status", lambda parser: None, handler)}
    sys.exit(main(sys.argv[1:], commands=commands))
    """
)


@pytest.mark.parametrize("stdin_mode", ["closed", "devnull"])
def test_closed_or_empty_stdin_never_blocks(stdin_mode):
    """In a real process with stdin closed or empty, the CLI finishes promptly (Requirement 1.2)."""
    stdin = subprocess.PIPE if stdin_mode == "closed" else subprocess.DEVNULL
    proc = subprocess.Popen([sys.executable, "-c", _CHILD, "--json", "status"], stdin=stdin,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=Path(__file__).parent)
    if proc.stdin is not None:
        proc.stdin.close()
    try:
        out, err = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        pytest.fail("the CLI blocked with standard input closed")

    assert proc.returncode == 0, err.decode(errors="replace")
    envelope = _envelope(out.decode("utf-8"))
    assert envelope["result"] == {"done": True}
    assert b"working" in err
