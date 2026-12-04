"""Source profiles: loading and checking ``sources/*.toml``, and the ``sources`` subcommand.

A source profile is one self-contained TOML file per collected source. The
fields ``key``, ``name``, ``adapter``, ``kind``, ``region``, ``domains``,
``aliases`` and the ``[access]`` table are shared by every adapter and checked
here; everything else is the adapter's part, checked by the adapter named in
``adapter`` through its ``check_profile``.

Every problem is reported with the file and the field it concerns, and one
profile's problems never change another profile's result, except that a domain
listed by two profiles is a problem for both. A key named like a credential is
reported by name only: its value never appears in a problem or any other output,
and it is removed before the adapter sees the profile.

Problems reported by an adapter's ``check_profile`` should start with the field
they concern, as in ``"kind: must be one of ..."``; that prefix becomes the
problem's field.
"""

from __future__ import annotations

import argparse
import math
import re
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.config import DEFAULT_SOURCES_DIR, AdapterLookup, check_sources_dir, default_adapter_lookup
from tracehound.errors import ExitCode, UsageError

KEY_PATTERN = re.compile(r"^[a-z0-9_]{2,32}$")
ACCESS_STATUSES = ("open", "partial", "paywalled", "blocked")
CREDENTIAL_WORDS = ("token", "password", "api_key", "cookie")
DEFAULT_MIN_INTERVAL_SECONDS = 2.0
MIN_INTERVAL_FLOOR = 1.0
SHARED_KEYS = ("key", "name", "adapter", "kind", "region", "domains", "aliases", "access")
ACCESS_KEYS = ("status", "note", "min_interval_seconds")

_ADAPTER_FIELD = re.compile(r"^([A-Za-z_][A-Za-z0-9_.\[\]-]*): (.+)$", re.DOTALL)


@dataclass(frozen=True)
class AccessNotes:
    """Facts about a site's access, never workarounds."""

    status: str                                          # open | partial | paywalled | blocked
    note: str = ""
    min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS   # per-host spacing; 2.0 when not set


@dataclass(frozen=True)
class SourceProfile:
    """The shared part of a profile; ``adapter_section`` holds everything else."""

    key: str
    name: str
    adapter: str
    kind: str
    region: str | None
    domains: tuple[str, ...]
    aliases: tuple[str, ...]
    access: AccessNotes
    adapter_section: Mapping[str, Any] = field(default_factory=dict)
    path: Path | None = None


@dataclass(frozen=True)
class ProfileProblem:
    """One problem with one profile file. ``field`` is empty for a problem with the file as a whole."""

    file: str
    field: str
    message: str

    def __str__(self) -> str:
        return f"{self.file}: {self.field}: {self.message}" if self.field else f"{self.file}: {self.message}"

    def as_dict(self) -> dict[str, str]:
        return {"file": self.file, "field": self.field, "message": self.message}


@dataclass(frozen=True)
class ProfileCheck:
    """The result of checking one profile file: the profile when valid, else its problems."""

    stem: str                       # file name without .toml
    file: str                       # the file as shown in problems, e.g. "sources/examplenews.toml"
    adapter: str | None             # the adapter field when it is a string
    problems: tuple[ProfileProblem, ...]
    profile: SourceProfile | None   # None when there is any problem

    @property
    def ok(self) -> bool:
        return not self.problems


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------


def _credential_keys(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    """``(field path, matched word)`` for every key, in any table, named like a credential."""
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            folded = str(key).casefold()
            word = next((w for w in CREDENTIAL_WORDS if w in folded), None)
            if word is not None:
                found.append((path, word))
            else:
                found.extend(_credential_keys(item, path))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found.extend(_credential_keys(item, f"{prefix}[{i}]"))
    return found


def _without_credentials(value: Any) -> Any:
    """A copy of parsed TOML with every credential-like key removed, at any depth."""
    if isinstance(value, dict):
        return {k: _without_credentials(v) for k, v in value.items()
                if not any(w in str(k).casefold() for w in CREDENTIAL_WORDS)}
    if isinstance(value, list):
        return [_without_credentials(v) for v in value]
    return value


def _read(path: Path, file: str) -> tuple[dict[str, Any] | None, list[ProfileProblem]]:
    try:
        raw = path.read_bytes()
    except OSError:
        return None, [ProfileProblem(file, "", "the file cannot be read")]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, [ProfileProblem(file, "", "the file is not valid UTF-8")]
    try:
        return tomllib.loads(text), []
    except tomllib.TOMLDecodeError as exc:
        return None, [ProfileProblem(file, "", f"the file is not valid TOML: {exc}")]


def _string_list(data: Mapping[str, Any], name: str, file: str,
                 problems: list[ProfileProblem]) -> tuple[str, ...]:
    value = data.get(name, [])
    if not isinstance(value, list):
        problems.append(ProfileProblem(file, name, f"{name} must be a list of strings"))
        return ()
    good: list[str] = []
    for i, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            problems.append(ProfileProblem(file, name, f"{name} entry {i + 1} must be a non-empty string"))
        else:
            good.append(item)
    return tuple(good)


def _required_string(data: Mapping[str, Any], name: str, file: str,
                     problems: list[ProfileProblem]) -> str | None:
    if name not in data:
        problems.append(ProfileProblem(file, name, f"{name} is required"))
        return None
    value = data[name]
    if not isinstance(value, str) or not value.strip():
        problems.append(ProfileProblem(file, name, f"{name} must be a non-empty string"))
        return None
    return value


def _access(data: Mapping[str, Any], file: str, problems: list[ProfileProblem]) -> AccessNotes | None:
    statuses = ", ".join(ACCESS_STATUSES[:-1]) + f" or {ACCESS_STATUSES[-1]}"
    table = data.get("access")
    if table is None:
        problems.append(ProfileProblem(file, "access.status", f"access.status is required and must be one of {statuses}"))
        return None
    if not isinstance(table, dict):
        problems.append(ProfileProblem(file, "access", "access must be a table"))
        return None
    ok = True
    status = table.get("status")
    if status not in ACCESS_STATUSES:
        problems.append(ProfileProblem(file, "access.status", f"access.status must be exactly one of {statuses}"))
        ok = False
    note = table.get("note", "")
    if not isinstance(note, str):
        problems.append(ProfileProblem(file, "access.note", "access.note must be a string"))
        ok = False
    interval = table.get("min_interval_seconds", DEFAULT_MIN_INTERVAL_SECONDS)
    if (not isinstance(interval, (int, float)) or isinstance(interval, bool) or not math.isfinite(interval)
            or interval < MIN_INTERVAL_FLOOR):
        problems.append(ProfileProblem(file, "access.min_interval_seconds",
                                       f"access.min_interval_seconds must be a number of at least {MIN_INTERVAL_FLOOR}"))
        ok = False
    return AccessNotes(status, note, float(interval)) if ok else None


def _adapter_problems(adapter: Any, data: Mapping[str, Any], path: Path, file: str) -> list[ProfileProblem]:
    out: list[ProfileProblem] = []
    for problem in adapter.check_profile(data, path):
        text = str(problem)
        match = _ADAPTER_FIELD.match(text)
        if match:
            out.append(ProfileProblem(file, match.group(1), match.group(2)))
        else:
            out.append(ProfileProblem(file, "", text))
    return out


def _normal_domain(domain: str) -> str:
    return domain.strip().casefold()


def _check_one(path: Path, file: str, data: dict[str, Any] | None, read_problems: list[ProfileProblem],
               domain_clashes: Mapping[str, Sequence[str]], lookup: AdapterLookup) -> ProfileCheck:
    stem = path.stem
    if data is None:
        return ProfileCheck(stem, file, None, tuple(read_problems), None)

    problems: list[ProfileProblem] = []
    for key_path, word in _credential_keys(data):
        # Only the key's name is reported; its value is never read into a message.
        problems.append(ProfileProblem(
            file, key_path,
            f"key {key_path!r} is named like a credential ({word}); profiles must not hold credentials"))
    clean = _without_credentials(data)

    key = _required_string(clean, "key", file, problems)
    if key is not None:
        if not KEY_PATTERN.fullmatch(key):
            problems.append(ProfileProblem(file, "key", f"key {key!r} must match ^[a-z0-9_]{{2,32}}$"))
        if key != stem:
            problems.append(ProfileProblem(file, "key", f"key {key!r} must equal the file name {stem!r}"))
    name = _required_string(clean, "name", file, problems)
    adapter_name = _required_string(clean, "adapter", file, problems)
    kind = _required_string(clean, "kind", file, problems)
    region = clean.get("region")
    if region is not None and (not isinstance(region, str) or not region.strip()):
        problems.append(ProfileProblem(file, "region", "region must be a non-empty string"))
        region = None
    domains = _string_list(clean, "domains", file, problems)
    for domain in domains:
        others = [o for o in domain_clashes.get(_normal_domain(domain), ()) if o != file]
        if others:
            problems.append(ProfileProblem(
                file, "domains", f"domain {domain!r} is also listed by {', '.join(others)}"))
    aliases = _string_list(clean, "aliases", file, problems)
    access = _access(clean, file, problems)

    adapter = None
    if adapter_name is not None:
        adapter = lookup(adapter_name)
        if adapter is None:
            problems.append(ProfileProblem(file, "adapter", f"no adapter named {adapter_name!r} is registered"))
        else:
            problems.extend(_adapter_problems(adapter, clean, path, file))

    profile = None
    if not problems:
        assert key and name and adapter_name and kind and access
        profile = SourceProfile(
            key=key, name=name, adapter=adapter_name, kind=kind, region=region, domains=domains,
            aliases=aliases, access=access,
            adapter_section={k: v for k, v in clean.items() if k not in SHARED_KEYS}, path=path,
        )
    return ProfileCheck(stem, file, adapter_name, tuple(problems), profile)


def _display(directory: Path, path: Path) -> str:
    return (directory / path.name).as_posix()


def check_profiles(directory: Path = DEFAULT_SOURCES_DIR, *,
                   adapters: AdapterLookup | None = None) -> dict[str, ProfileCheck]:
    """Check every ``*.toml`` file in ``directory``; results by file name stem, in name order.

    A missing directory gives no results. Each file gets the shared checks and,
    when its ``adapter`` is registered, that adapter's ``check_profile`` only.
    """
    lookup = adapters or default_adapter_lookup
    directory = Path(directory)
    if not directory.is_dir():
        return {}
    paths = sorted((p for p in directory.glob("*.toml") if p.is_file()), key=lambda p: p.name)

    parsed: list[tuple[Path, str, dict[str, Any] | None, list[ProfileProblem]]] = []
    owners: dict[str, list[str]] = {}
    for path in paths:
        file = _display(directory, path)
        data, problems = _read(path, file)
        parsed.append((path, file, data, problems))
        if data is not None and isinstance(data.get("domains"), list):
            for domain in {_normal_domain(d) for d in data["domains"] if isinstance(d, str) and d.strip()}:
                owners.setdefault(domain, []).append(file)

    return {path.stem: _check_one(path, file, data, problems, owners, lookup)
            for path, file, data, problems in parsed}


def check_profile(path: Path, *, adapters: AdapterLookup | None = None) -> list[ProfileProblem]:
    """Problems with one profile file, checked alongside the other profiles in its folder."""
    path = Path(path)
    result = check_profiles(path.parent, adapters=adapters).get(path.stem)
    if result is None:
        return [ProfileProblem(path.as_posix(), "", "no such source profile file")]
    return list(result.problems)


def load_profiles(directory: Path = DEFAULT_SOURCES_DIR, *,
                  adapters: AdapterLookup | None = None) -> dict[str, SourceProfile]:
    """The valid profiles in ``directory`` by key. Rejected profiles are left out."""
    return {key: check.profile for key, check in check_profiles(directory, adapters=adapters).items()
            if check.profile is not None}


AUTO_PROFILES_DIR = "sources"   # automatic news profiles, inside the run folder
# The outlet registry: news profiles shipped with the package (Requirement 11.2).
REGISTRY_DIR = Path(__file__).resolve().parent / "sources" / "news"
REGISTRY_ADAPTER = "news"


def _merge(out: dict[str, SourceProfile], extra: Mapping[str, SourceProfile]) -> None:
    """Add the profiles in ``extra`` whose key and domains no profile in ``out`` uses yet."""
    taken = {_normal_domain(d) for p in out.values() for d in p.domains}
    for key, profile in extra.items():
        domains = {_normal_domain(d) for d in profile.domains}
        if key not in out and not domains & taken:
            out[key] = profile
            taken |= domains


def registry_checks(*, adapters: AdapterLookup | None = None) -> dict[str, ProfileCheck]:
    """The checked profiles of the outlet registry, by key."""
    return check_profiles(REGISTRY_DIR, adapters=adapters)


def registry_keys(profiles: Mapping[str, SourceProfile]) -> list[str]:
    """Keys of the profiles in ``profiles`` read from the outlet registry, in name order."""
    folder = REGISTRY_DIR.resolve()
    return sorted(k for k, p in profiles.items()
                  if p.path is not None and Path(p.path).resolve().parent == folder)


def load_run_profiles(directory: Path, run_dir: Path | None, *,
                      adapters: AdapterLookup | None = None) -> dict[str, SourceProfile]:
    """The valid profiles in ``directory``, then the outlet registry's, then the run's automatic profiles in
    ``<run_dir>/sources/``.

    A registry or automatic profile whose key or one of whose domains an
    earlier profile already uses is left out.
    """
    out = dict(load_profiles(directory, adapters=adapters))
    if Path(directory).resolve() != REGISTRY_DIR:
        _merge(out, load_profiles(REGISTRY_DIR, adapters=adapters))
    if run_dir is not None:
        _merge(out, load_profiles(Path(run_dir) / AUTO_PROFILES_DIR, adapters=adapters))
    return out


def run_include(include: Sequence[str], run_adapter: str, profiles: Mapping[str, SourceProfile]) -> tuple[str, ...]:
    """The run's included keys: ``include`` as given, or, for a news run whose ``sources.include`` is empty,
    every outlet registry profile in ``profiles`` (Requirement 11.2)."""
    if include or run_adapter != REGISTRY_ADAPTER:
        return tuple(include)
    return tuple(k for k in registry_keys(profiles) if profiles[k].adapter == run_adapter)


def auto_profile_keys(profiles: Mapping[str, SourceProfile], run_dir: Path) -> list[str]:
    """Keys of the profiles read from ``<run_dir>/sources/``, in name order."""
    folder = (Path(run_dir) / AUTO_PROFILES_DIR).resolve()
    return sorted(k for k, p in profiles.items()
                  if p.path is not None and Path(p.path).resolve().parent == folder)


def check_included(include: Iterable[str], run_adapter: str, checks: Mapping[str, ProfileCheck], *,
                   directory: Path = DEFAULT_SOURCES_DIR) -> None:
    """Check the keys in ``sources.include`` against checked profiles (Requirements 2.6, 2.14).

    ``directory`` is the profiles folder ``checks`` came from; errors name it.
    Raises ``UsageError`` for the first key that names no profile, names a
    rejected profile, or names a profile whose adapter differs from ``run_adapter``.
    """
    for key in include:
        check = checks.get(key)
        if check is None:
            raise UsageError(f"sources.include: no source profile named {key!r} in '{Path(directory)}'",
                             code="config.sources", field="sources.include")
        if check.adapter is not None and check.adapter != run_adapter:
            raise UsageError(
                f"sources.include: source profile {key!r} uses adapter {check.adapter!r}, "
                f"but run.adapter is {run_adapter!r}",
                code="config.sources", field="sources.include")
        if check.problems:
            raise UsageError(
                f"sources.include: source profile {key!r} is rejected: "
                + "; ".join(str(p) for p in check.problems),
                code="config.sources", field="sources.include")


# ---------------------------------------------------------------------------
# The `sources` subcommand
# ---------------------------------------------------------------------------

_ALL = object()


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--check", nargs="?", const=_ALL, default=None, metavar="KEY",
                        help="check the named profile, or every profile when no key is given")
    parser.add_argument("--adapter", default=None, metavar="NAME",
                        help="only profiles whose adapter field is NAME")


def _summary(check: ProfileCheck) -> dict[str, Any]:
    profile = check.profile
    return {
        "key": check.stem,
        "file": check.file,
        "adapter": check.adapter,
        "name": profile.name if profile else None,
        "kind": profile.kind if profile else None,
        "region": profile.region if profile else None,
        "domains": list(profile.domains) if profile else [],
        "access_status": profile.access.status if profile else None,
        "valid": check.ok,
        "problems": len(check.problems),
    }


def sources_command(directory: Path | None = None, *,
                    adapters: AdapterLookup | None = None) -> Command:
    """Build the ``sources`` subcommand for an adapter lookup.

    The command reads profiles only from the folder named by the global
    ``--sources-dir`` option (default ``./sources``), or from ``directory``
    when one is given here (Requirement 14.8). A folder that does not exist
    exits USAGE naming it (Requirement 2.18).
    """

    def handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
        folder = Path(directory if directory is not None else ctx.sources_dir)
        check_sources_dir(folder, "--sources-dir", code="usage.sources_dir")
        checks = check_profiles(folder, adapters=adapters)
        if args.check is not None and directory is None and folder.resolve() != REGISTRY_DIR:
            # --check also checks the outlet registry; the listing shows the profiles folder only (Req 14.8)
            checks = dict(sorted({**registry_checks(adapters=adapters), **checks}.items()))
        warnings: list[str] = []
        selected = [c for c in checks.values() if args.adapter is None or c.adapter == args.adapter]

        if args.check is None:
            rows = [_summary(c) for c in selected]
            lines = [f"{r['key']}\t{r['adapter'] or '-'}\t{r['kind'] or '-'}\t{r['name'] or '-'}"
                     + ("" if r["valid"] else f"\t({r['problems']} problems; run sources --check {r['key']})")
                     for r in rows]
            return CommandResult(result={"profiles": rows}, warnings=warnings, text="\n".join(lines))

        if args.check is not _ALL:
            check = checks.get(args.check)
            if check is None:
                raise UsageError(f"no source profile named {args.check!r} in {folder.as_posix()}/",
                                 code="usage.sources")
            if check not in selected:
                raise UsageError(f"source profile {args.check!r} uses adapter {check.adapter!r}, "
                                 f"not {args.adapter!r}", code="usage.sources")
            selected = [check]

        problems = [p for c in selected for p in c.problems]
        result = {
            "checked": [{"key": c.stem, "file": c.file, "valid": c.ok} for c in selected],
            "problems": [p.as_dict() for p in problems],
        }
        text = "\n".join(f"{c.stem}: {'ok' if c.ok else f'{len(c.problems)} problems'}" for c in selected)
        return CommandResult(
            result=result,
            exit_code=ExitCode.USAGE if problems else ExitCode.OK,
            warnings=warnings,
            errors=[{"code": "profile.invalid", "message": str(p)} for p in problems],
            text=text,
        )

    return Command(name="sources", help="list source profiles, or check them against their adapter",
                   configure=_configure, handler=handler)


register(sources_command())
