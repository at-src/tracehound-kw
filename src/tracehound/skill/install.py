"""``tracehound skill``: print the agent skill or install it where agents are detected (Requirements 36.1-36.9).

``--print`` prints the skill files. ``--install`` with no folder looks for the
markers in ``agents.toml`` in the current folder (the home folder with
``--user``) and writes the files into each detected agent's location;
``--install <dir>`` writes them into that folder only. Nothing is written
outside those locations. A file with the same content is left alone, and a
file with different content is kept unless ``--force`` is given. With no agent
detected nothing is written and the command exits USAGE, naming the supported
agents.
"""

from __future__ import annotations

import argparse
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError

SKILL_FILES: tuple[str, ...] = ("SKILL.md", "model-steps.md", "graph-queries.md", "reporting.md")


@dataclass(frozen=True)
class AgentTarget:
    name: str
    detect: tuple[str, ...]
    install_dir: str
    layout: str


@dataclass
class InstallReport:
    written: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)      # different content, kept without --force
    unchanged: list[str] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)


def skill_text(name: str) -> str:
    return resources.files("tracehound.skill").joinpath(name).read_text(encoding="utf-8")


def load_agent_registry() -> list[AgentTarget]:
    data = tomllib.loads(skill_text("agents.toml"))
    return [AgentTarget(str(a["name"]), tuple(a["detect"]), str(a["install_dir"]), str(a.get("layout", "skill_folder")))
            for a in data.get("agent", [])]


def detect_agents(base: Path, registry: list[AgentTarget]) -> list[AgentTarget]:
    return [a for a in registry if any((Path(base) / marker).exists() for marker in a.detect)]


def _safe_dir(base: Path, relative: str) -> Path:
    target = (Path(base) / relative).resolve()
    if Path(base).resolve() not in (target, *target.parents):
        raise UsageError(f"install folder {relative!r} is outside {str(base)!r}", code="usage.skill")
    return target


def install_into(folder: Path, *, force: bool, report: InstallReport) -> None:
    for name in SKILL_FILES:
        path = Path(folder) / name
        text = skill_text(name)
        try:
            if path.is_file():
                if path.read_text(encoding="utf-8") == text:
                    report.unchanged.append(path.as_posix())
                    continue
                if not force:
                    report.skipped.append(path.as_posix())
                    continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            report.written.append(path.as_posix())
        except OSError as exc:
            report.errors.append({"path": path.as_posix(), "message": str(exc)})


def _skill_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:  # noqa: ARG001
    if args.print:
        text = "\n\n".join(f"===== {name} =====\n{skill_text(name)}" for name in SKILL_FILES)
        return CommandResult(result={"files": {n: skill_text(n) for n in SKILL_FILES}}, text=text)
    if args.install is None:
        raise UsageError("give --print or --install [<dir>]", code="usage.arguments", field="install")
    report = InstallReport()
    if args.install:
        install_into(Path(args.install), force=args.force, report=report)
        targets = [args.install]
    else:
        base = Path.home() if args.user else Path.cwd()
        registry = load_agent_registry()
        found = detect_agents(base, registry)
        if not found:
            names = ", ".join(f"{a.name} ({' or '.join(a.detect)})" for a in registry)
            raise UsageError(f"no supported agent found in {base.as_posix()}; supported: {names}. "
                             "Use --install <dir> to copy the skill into a folder", code="usage.skill", field="install")
        for agent in found:
            install_into(_safe_dir(base, agent.install_dir), force=args.force, report=report)
        targets = [a.name for a in found]
    result = {"targets": targets, "written": report.written, "skipped": report.skipped,
              "unchanged": report.unchanged, "errors": report.errors}
    lines = [f"{len(report.written)} written, {len(report.unchanged)} unchanged, {len(report.skipped)} kept "
             "(different content; use --force to replace)"] + [f"error: {e['path']}: {e['message']}"
                                                              for e in report.errors]
    from tracehound.errors import ExitCode  # noqa: PLC0415

    return CommandResult(result=result, exit_code=ExitCode.ERROR if report.errors else ExitCode.OK,
                         text="\n".join(lines))


def _configure_skill(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--print", action="store_true", default=False, help="print the skill files")
    group.add_argument("--install", nargs="?", const="", default=None, metavar="DIR",
                       help="install into detected agents' folders, or into DIR")
    parser.add_argument("--user", action="store_true", default=False, help="detect agents in the home folder")
    parser.add_argument("--force", action="store_true", default=False, help="replace files with different content")


register(Command(name="skill", help="print the agent skill or install it for detected agents",
                 configure=_configure_skill, handler=_skill_handler))

__all__ = ["AgentTarget", "InstallReport", "detect_agents", "install_into", "load_agent_registry"]