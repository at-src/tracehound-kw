"""Command-line entry point. Every function of tracehound is a subcommand.

The CLI never reads standard input. With ``--json`` it prints exactly one JSON
object (the ``Envelope``) to standard output; logs, progress, warnings and
plain-mode errors go to standard error in every mode.

Subcommands are added with ``register`` by the module that implements them.
"""

from __future__ import annotations

import argparse
import importlib
import json
import logging
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, TypedDict

from tracehound import __version__
from tracehound.config import DEFAULT_SOURCES_DIR
from tracehound.errors import ExitCode, TracehoundError, UsageError, error_entry, exit_code_for

PROG = "tracehound"
DEFAULT_RUNS_DIR = Path("runs")
LOGGER_NAME = "tracehound"

_COMMAND_NAME = re.compile(r"[a-z]+")


class Envelope(TypedDict):
    """The JSON object printed with ``--json``."""

    ok: bool
    command: str                 # "collect"
    run: str | None              # "demo"
    generation: int | None       # 2
    exit_code: int
    result: dict                 # subcommand-specific, documented per subcommand
    warnings: list[str]
    errors: list[dict]           # {"code": "config.window", "message": "..."}


@dataclass(frozen=True)
class Context:
    """Global options and the logger, passed to every subcommand handler."""

    json: bool
    quiet: bool
    runs_dir: Path
    log: logging.Logger
    sources_dir: Path = DEFAULT_SOURCES_DIR   # --sources-dir, as given (relative to the working folder)


@dataclass
class CommandResult:
    """What a subcommand handler returns.

    ``text`` is the plain-mode output; when it is ``None`` plain mode prints
    ``result`` as indented JSON. A handler that fails raises an exception from
    ``tracehound.errors`` instead of returning.
    """

    result: dict[str, Any] = field(default_factory=dict)
    exit_code: ExitCode = ExitCode.OK
    run: str | None = None
    generation: int | None = None
    warnings: list[str] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    text: str | None = None


Handler = Callable[[argparse.Namespace, Context], CommandResult]


@dataclass(frozen=True)
class Command:
    """One subcommand: its name, help line, argument setup and handler."""

    name: str
    help: str
    configure: Callable[[argparse.ArgumentParser], None]
    handler: Handler


_COMMANDS: dict[str, Command] = {}

# Modules that register built-in subcommands when imported. They are imported
# on first use, so importing ``tracehound.cli`` alone registers nothing.
BUILTIN_COMMAND_MODULES: tuple[str, ...] = ("tracehound.runs", "tracehound.profiles", "tracehound.adapters.base",
                                            "tracehound.collect.run", "tracehound.analyse.cite_stage",
                                            "tracehound.analyse.trace", "tracehound.analyse.rank",
                                            "tracehound.analyse.tone", "tracehound.analyse.claims",
                                            "tracehound.analyse.resolve", "tracehound.analyse.language",
                                            "tracehound.analyse.search", "tracehound.report.export",
                                            "tracehound.report.serve", "tracehound.report.build",
                                            "tracehound.update", "tracehound.report.diff",
                                            "tracehound.compare", "tracehound.skill.install")


def load_builtin_commands() -> None:
    """Import every module in ``BUILTIN_COMMAND_MODULES`` so its subcommands are registered."""
    for module in BUILTIN_COMMAND_MODULES:
        importlib.import_module(module)


def register(command: Command) -> Command:
    """Add a subcommand. Names are single lowercase words and must be unique."""
    if not _COMMAND_NAME.fullmatch(command.name):
        raise ValueError(f"subcommand name must be a single lowercase word: {command.name!r}")
    if command.name in _COMMANDS:
        raise ValueError(f"subcommand already registered: {command.name!r}")
    _COMMANDS[command.name] = command
    return command


def registered_commands() -> dict[str, Command]:
    """The registered subcommands by name, in registration order."""
    load_builtin_commands()
    return dict(_COMMANDS)


class _ParserExit(Exception):
    """Raised instead of ``sys.exit`` by the parser, for help and version output."""

    def __init__(self, status: int, output: str, *, version: bool = False) -> None:
        super().__init__(output)
        self.status = status
        self.output = output
        self.version = version


class _Parser(argparse.ArgumentParser):
    """An argument parser that raises instead of printing and exiting."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._buffer: list[str] = []

    def _print_message(self, message: str, file: Any = None) -> None:  # noqa: ARG002
        if message:
            self._buffer.append(message)

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if message:
            self._buffer.append(message)
        output = "".join(self._buffer)
        self._buffer.clear()
        raise _ParserExit(status, output)

    def error(self, message: str) -> NoReturn:
        raise UsageError(f"{self.prog}: {message}", code="usage.arguments")


class _VersionAction(argparse.Action):
    def __init__(self, option_strings: list[str], dest: str = argparse.SUPPRESS, **kwargs: Any) -> None:
        super().__init__(option_strings, dest=dest, nargs=0, default=argparse.SUPPRESS, **kwargs)

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        raise _ParserExit(0, f"{PROG} {__version__}\n", version=True)


def _add_global_options(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    """Global options, accepted before or after the subcommand name.

    On subcommand parsers the defaults are suppressed, so a value given before
    the subcommand is not overwritten.
    """
    def default(value: Any) -> Any:
        return value if defaults else argparse.SUPPRESS

    parser.add_argument("--json", action="store_true", default=default(False),
                        help="print exactly one JSON object to standard output")
    parser.add_argument("--runs-dir", type=Path, default=default(DEFAULT_RUNS_DIR), metavar="PATH",
                        help="folder that holds run folders (default: ./runs)")
    parser.add_argument("--sources-dir", type=Path, default=default(DEFAULT_SOURCES_DIR), metavar="PATH",
                        help="folder that holds the source profiles (default: ./sources); "
                             "init records it in run.toml for the run's later stages")
    parser.add_argument("--quiet", action="store_true", default=default(False),
                        help="log only warnings and errors to standard error")


def build_parser(commands: Mapping[str, Command] | None = None) -> argparse.ArgumentParser:
    """Build the argument parser for the given subcommands (default: the registered ones)."""
    if commands is None:
        load_builtin_commands()
        commands = _COMMANDS
    parser = _Parser(prog=PROG, description="Trace a claim through a set of dated documents that cite each other.")
    _add_global_options(parser, defaults=True)
    parser.add_argument("--version", action=_VersionAction, help="print the version and exit")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>", parser_class=_Parser)
    for command in commands.values():
        sub = subparsers.add_parser(command.name, help=command.help, description=command.help)
        _add_global_options(sub, defaults=False)
        command.configure(sub)
        sub.set_defaults(_handler=command.handler)
    return parser


def _wants_json(argv: list[str]) -> bool:
    """Whether ``--json`` was given, read before parsing so usage errors honour it."""
    for token in argv:
        if token == "--":
            return False
        if token == "--json":
            return True
    return False


def _guess_command(argv: list[str], commands: Mapping[str, Command]) -> str:
    """The subcommand named in ``argv``, for envelopes of runs that failed to parse."""
    for token in argv:
        if token == "--":
            break
        if token in commands:
            return token
    return ""


def _envelope(command: str, outcome: CommandResult) -> Envelope:
    exit_code = int(outcome.exit_code)
    return Envelope(
        ok=exit_code == ExitCode.OK,
        command=command,
        run=outcome.run,
        generation=outcome.generation,
        exit_code=exit_code,
        result=outcome.result,
        warnings=list(outcome.warnings),
        errors=list(outcome.errors),
    )


def _emit(command: str, outcome: CommandResult, *, as_json: bool) -> int:
    if as_json:
        sys.stdout.write(json.dumps(_envelope(command, outcome), ensure_ascii=False, default=str) + "\n")
    else:
        for warning in outcome.warnings:
            sys.stderr.write(f"{PROG}: warning: {warning}\n")
        for error in outcome.errors:
            sys.stderr.write(f"{PROG}: error: {error.get('message', '')} [{error.get('code', '')}]\n")
        if outcome.text is not None:
            if outcome.text:
                sys.stdout.write(outcome.text if outcome.text.endswith("\n") else outcome.text + "\n")
        elif outcome.result:
            sys.stdout.write(json.dumps(outcome.result, ensure_ascii=False, indent=2, default=str) + "\n")
    sys.stdout.flush()
    return int(outcome.exit_code)


def _failure(exc: BaseException) -> CommandResult:
    return CommandResult(exit_code=exit_code_for(exc), errors=[error_entry(exc)])


def _start_logging(quiet: bool) -> tuple[logging.Logger, logging.Handler]:
    log = logging.getLogger(LOGGER_NAME)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(f"{PROG}: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.WARNING if quiet else logging.INFO)
    log.propagate = False
    return log, handler


def _utf8_output() -> None:
    """Print UTF-8 whatever the console code page, so headlines and names in any script never fail to print."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure) and (getattr(stream, "encoding", None) or "").lower() not in ("utf-8", "utf8"):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None, *, commands: Mapping[str, Command] | None = None) -> int:
    """Parse arguments, run one subcommand, print a result, return an exit code."""
    _utf8_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    if commands is None:
        load_builtin_commands()
        commands = _COMMANDS
    as_json = _wants_json(argv)
    parser = build_parser(commands)

    try:
        args = parser.parse_args(argv)
    except _ParserExit as done:
        # --help or --version: plain text normally, wrapped in the envelope under --json.
        if as_json:
            result = {"version": __version__} if done.version else {"help": done.output}
            return _emit(_guess_command(argv, commands), CommandResult(result=result, exit_code=ExitCode(done.status)),
                         as_json=True)
        sys.stdout.write(done.output)
        sys.stdout.flush()
        return done.status
    except UsageError as exc:
        return _emit(_guess_command(argv, commands), _failure(exc), as_json=as_json)

    if args.command is None:
        exc = UsageError(f"{PROG}: a subcommand is required", code="usage.arguments")
        return _emit("", _failure(exc), as_json=args.json)

    log, log_handler = _start_logging(args.quiet)
    context = Context(json=args.json, quiet=args.quiet, runs_dir=args.runs_dir, log=log,
                      sources_dir=args.sources_dir)
    try:
        try:
            outcome = args._handler(args, context)
        except Exception as exc:  # every failure ends through the one mapping in errors.py
            if not isinstance(exc, TracehoundError):
                log.error("unexpected error in %s", args.command, exc_info=True)
            outcome = _failure(exc)
            run = getattr(args, "run", None)
            outcome.run = run if isinstance(run, str) else None
        return _emit(args.command, outcome, as_json=args.json)
    finally:
        log.removeHandler(log_handler)


if __name__ == "__main__":  # pragma: no cover
    # Run through the importable module, so subcommands registered against
    # ``tracehound.cli`` are the ones this entry point sees.
    from tracehound import cli as _cli

    sys.exit(_cli.main())
