"""``tracehound trace <url>``: start a news trace from one link (Requirements 11.1, 11.7).

The seed page is read through the shared fetcher (honest user agent,
robots.txt followed) and extracted with the news adapter. Its headline, date
and host give the run's name, topic, subject and window unless options give
them. The run is then created by the ``init`` handler (adapter ``news``, an
empty ``sources.include`` so every registry profile applies, the URL as the
one seed) and run by the ``run`` handler, whose exit code and result are
returned.

- Run name: ``--name``, else ``<host without www., dots as ->-<YYYY-MM-DD>``
  from the page date (or ``--start`` when the page has no date). An existing
  run exits USAGE.
- Topic: the headline. Subject: ``--subject``, else the headline trimmed to
  at most ``SUBJECT_WORDS`` words.
- Window: ``--start``, else the page date minus ``WINDOW_DAYS_BEFORE`` days;
  ``--end``, else today (UTC). An undated seed without ``--start`` exits USAGE.

The pages read for the seed are copied into the new run's cache, so
``collect`` does not request them again.

``--keyword`` (repeatable) sets ``relevance.keywords_any`` and ``--prefilter``
/ ``--no-prefilter`` (default on) set ``relevance.listing_prefilter``. The
result carries the listed entries skipped by the headline prefilter, per
source and in total (Requirement 11.8).
"""

from __future__ import annotations

import argparse
import datetime
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tracehound.cli import CommandResult, Context
from tracehound.errors import UsageError

SUBJECT_WORDS = 8
WINDOW_DAYS_BEFORE = 7
MAX_RUN_NAME = 64
_DATE_SUFFIX = len("-YYYY-MM-DD")
_REASONS = {
    "robots": "robots.txt disallows it for tracehound",
    "empty_text": "the page has no article text",
}

# Options that belong to one form of ``trace`` only, with their defaults.
SEED_OPTIONS: dict[str, Any] = {"name": None, "subject": None, "alias": [], "start": None, "end": None,
                                "offline": False, "approve_model_calls": False, "keyword": [], "prefilter": None}


@dataclass(frozen=True)
class SeedPage:
    url: str
    canonical_url: str
    headline: str
    date: datetime.date | None


def is_seed_url(value: str) -> bool:
    """Whether the first argument of ``trace`` is a URL (the seed form) rather than a run name."""
    return value.strip().lower().startswith(("http://", "https://"))


def today() -> datetime.date:
    """Today in UTC."""
    return datetime.datetime.now(datetime.timezone.utc).date()


def seed_fetcher(cache_dir: Path) -> Any:
    """The shared fetcher, with default collect settings, caching into ``cache_dir``."""
    from tracehound.collect.fetch import Fetcher  # noqa: PLC0415
    from tracehound.config import CollectSettings  # noqa: PLC0415

    return Fetcher(CollectSettings(), cache_dir, 1)


def run_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """The ``tracehound run`` handler."""
    from tracehound.cli import registered_commands  # noqa: PLC0415

    return registered_commands()["run"].handler(args, ctx)


def _init_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    from tracehound.cli import registered_commands  # noqa: PLC0415

    return registered_commands()["init"].handler(args, ctx)


def read_seed(url: str, fetcher: Any) -> SeedPage:
    """Read and extract the seed page; raises ``UsageError`` naming the reason when it cannot be read."""
    from tracehound.adapters.base import Unreadable, get_adapter  # noqa: PLC0415
    from tracehound.collect.records import Candidate  # noqa: PLC0415
    from tracehound.config import Window  # noqa: PLC0415
    from tracehound.profiles import AccessNotes, SourceProfile  # noqa: PLC0415

    host = (urlsplit(url).hostname or "").lower()
    profile = SourceProfile(key="seeds", name="seeds", adapter="news", kind="site", region=None,
                            domains=(host,), aliases=(), access=AccessNotes("open"))
    candidate = Candidate(source="seeds", url=url, canonical_url=url, listed_date=None, listed_title=None,
                          method="seed", listing_url=None, payload_path=None, found_by="seed")
    window = Window(datetime.date(1900, 1, 1), today())
    doc = get_adapter("news").read(candidate, profile, window, fetcher)
    if isinstance(doc, Unreadable):
        reason = _REASONS.get(doc.reason)
        if reason is None:
            detail = doc.fetch_result.reason if doc.fetch_result is not None and doc.fetch_result.reason else ""
            reason = f"{doc.reason}{': ' + detail if detail else ''}"
        raise UsageError(f"seed URL {url!r} cannot be read: {reason}", code="usage.seed", field="url")
    day = datetime.date.fromisoformat(doc.date[:10]) if doc.date else None
    return SeedPage(url=url, canonical_url=doc.canonical_url, headline=doc.headline, date=day)


def derive_name(url: str, day: datetime.date) -> str:
    """``<host without www., dots as ->-<YYYY-MM-DD>``, the host trimmed so the name fits a run name."""
    host = (urlsplit(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    stem = "".join(c if c.isalnum() else "-" for c in host)[: MAX_RUN_NAME - _DATE_SUFFIX].strip("-") or "seed"
    return f"{stem}-{day.isoformat()}"


def trim_words(text: str, limit: int = SUBJECT_WORDS) -> str:
    return " ".join(text.split()[:limit])


def _parse_day(value: str, option: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise UsageError(f"{option} {value!r} is not a date in the form YYYY-MM-DD", code="usage.arguments",
                         field=option.lstrip("-")) from None


def prefilter_counts(run_dir: Path) -> dict[str, Any]:
    """Listed entries skipped by the headline prefilter, per source and in total, summed over the run's
    generations from the completeness record (Requirement 11.8); zero when collect has not run."""
    from tracehound.collect.completeness import load_records  # noqa: PLC0415
    from tracehound.collect.run import COLLECT_DIR  # noqa: PLC0415

    per_source: dict[str, int] = {}
    for by_source in load_records(run_dir / COLLECT_DIR).values():
        for key, rec in by_source.items():
            per_source[key] = per_source.get(key, 0) + int(rec.skipped_prefilter)
    per_source = {k: per_source[k] for k in sorted(per_source, key=lambda k: (-per_source[k], k))}
    return {"total": sum(per_source.values()), "per_source": per_source}


def trace_url(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound trace <url>``: read the seed, create the run as ``init`` does and run it as ``run`` does."""
    from tracehound.collect.run import CACHE_DIR  # noqa: PLC0415
    from tracehound.config import check_seed_url  # noqa: PLC0415
    from tracehound.runs import check_run_name  # noqa: PLC0415

    url = check_seed_url(args.run.strip(), "url")
    args.run = None   # not a run name; set once the run is named
    for option in ("id", "url", "to"):
        if getattr(args, option, None) is not None:
            raise UsageError(f"--{option} is for tracing a document in an existing run (trace <run> --{option} ...),"
                             " not for trace <url>", code="usage.arguments", field=option)
    start = _parse_day(args.start, "--start") if args.start is not None else None
    end = _parse_day(args.end, "--end") if args.end is not None else today()
    if args.name is not None:
        check_run_name(args.name)
    keywords = [k.strip() for k in (args.keyword or []) if k.strip()]
    prefilter = args.prefilter is not False
    with tempfile.TemporaryDirectory(prefix="tracehound-seed-") as cache:
        seed = read_seed(url, seed_fetcher(Path(cache)))
        if seed.date is None and start is None:
            raise UsageError("seed has no date; give --start", code="usage.seed", field="start")
        name = check_run_name(args.name if args.name is not None else derive_name(seed.canonical_url or url,
                                                                                   seed.date or start))
        run_dir = Path(ctx.runs_dir) / name
        if run_dir.exists():
            raise UsageError(f"run {name!r} already exists in {str(ctx.runs_dir)!r}; give another name with --name "
                             f"or extend it with tracehound update {name}", code="usage.run", field="name")
        if start is None:
            start = seed.date - datetime.timedelta(days=WINDOW_DAYS_BEFORE)
        subject = args.subject if args.subject is not None else trim_words(seed.headline)
        init_args = argparse.Namespace(
            run=name, from_config=None, adapter="news", topic=seed.headline, subject=subject,
            alias=list(args.alias or []), start=start.isoformat(), end=end.isoformat(), event=None, sources=[],
            seed=[url], link_list=None, archive_fallback=False, sources_dir=ctx.sources_dir,
            keywords_any=keywords, listing_prefilter=prefilter)
        init = _init_handler(init_args, ctx)
        args.run = name
        shutil.copytree(cache, run_dir / CACHE_DIR, dirs_exist_ok=True)

    ctx.log.info("trace: created run %s from %s", name, url)
    run_args = argparse.Namespace(run=name, offline=bool(args.offline),
                                  approve_model_calls=bool(args.approve_model_calls), seed=[], link_list=None,
                                  archive_fallback=False)
    outcome = run_handler(run_args, ctx)
    skipped = prefilter_counts(run_dir)
    info = {"name": name, "topic": seed.headline, "subject": subject, "aliases": list(args.alias or []),
            "keywords": keywords, "listing_prefilter": prefilter,
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "seed": {"url": url, "canonical_url": seed.canonical_url, "headline": seed.headline,
                     "date": seed.date.isoformat() if seed.date is not None else None},
            "init": init.result, "skipped_prefilter": skipped}
    lines = [f"created run {name} from {url}", f"  topic: {seed.headline}", f"  subject: {subject}",
             f"  window: {start.isoformat()} to {end.isoformat()}"]
    ctx.log.info("trace: listed entries skipped by the headline prefilter: %d%s", skipped["total"],
                 f" ({', '.join(f'{k} {n}' for k, n in skipped['per_source'].items())})"
                 if skipped["per_source"] else "")
    text = "\n".join(lines) + ("\n" + outcome.text if outcome.text else "")
    return CommandResult(result={**info, "run": outcome.result}, exit_code=outcome.exit_code, run=name,
                         generation=outcome.generation if outcome.generation is not None else init.generation,
                         warnings=list(outcome.warnings), errors=list(outcome.errors), text=text)


def add_seed_options(parser: argparse.ArgumentParser) -> None:
    """The options of ``trace <url>``."""
    group = parser.add_argument_group("trace <url> (start a news trace from one link)")
    group.add_argument("--name", default=None, help="run name (default: <domain>-<page date>)")
    group.add_argument("--subject", default=None, help="the subject's name (default: the headline, at most "
                                                       f"{SUBJECT_WORDS} words)")
    group.add_argument("--alias", action="append", default=[], help="another name for the subject (repeatable)")
    group.add_argument("--start", default=None, metavar="DATE",
                       help=f"first day of the window (default: the page date minus {WINDOW_DAYS_BEFORE} days)")
    group.add_argument("--end", default=None, metavar="DATE", help="last day of the window (default: today, UTC)")
    group.add_argument("--keyword", action="append", default=[], metavar="K",
                       help="a kept story must also contain at least one keyword (repeatable; relevance.keywords_any)")
    prefilter = group.add_mutually_exclusive_group()
    prefilter.add_argument("--prefilter", dest="prefilter", action="store_true", default=None,
                           help="skip listed entries whose title does not name the subject or an alias (default)")
    prefilter.add_argument("--no-prefilter", dest="prefilter", action="store_false", default=None,
                           help="read and judge every in-window listed story by its text (slower)")
    group.add_argument("--offline", action="store_true", default=False,
                       help="run's collect and cite read only from the run's cache")
    group.add_argument("--approve-model-calls", action="store_true", default=False,
                       help="approve the planned model calls of claims and tone")


__all__ = ["SeedPage", "add_seed_options", "derive_name", "is_seed_url", "prefilter_counts", "read_seed",
           "trace_url"]
