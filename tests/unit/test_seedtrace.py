"""``tracehound trace <url>``: a news trace started from one link (Requirements 11.1, 11.7)."""

from __future__ import annotations

import datetime
import json
import tomllib

import pytest

from tests.fakes.transport import FakeClock, FakeTransport, response
from tracehound import seedtrace
from tracehound.cli import CommandResult, main
from tracehound.collect.fetch import Fetcher
from tracehound.config import CollectSettings
from tracehound.errors import ExitCode

SEED = "https://www.news.example/world/2025/03/10/story"
HEADLINE = "Regional council approves the new harbour plan after a long public debate"


def _page(date: str | None) -> bytes:
    meta = f'<meta property="article:published_time" content="{date}T09:00:00Z">' if date else ""
    para = "The council voted on the harbour plan on Monday after months of hearings and public comment. " * 8
    return (f"<html><head><title>{HEADLINE}</title>{meta}"
            f'<link rel="canonical" href="https://news.example/world/2025/03/10/story"></head>'
            f"<body><article><h1>{HEADLINE}</h1><p>{para}</p><p>{para}</p></article></body></html>").encode()


@pytest.fixture
def env(tmp_path, monkeypatch, capsys):
    (tmp_path / "sources").mkdir()
    monkeypatch.chdir(tmp_path)
    transport = FakeTransport(FakeClock())
    calls: list = []

    def fetcher(cache_dir):
        return Fetcher(CollectSettings(), cache_dir, 1, clock=transport.clock, transport=transport)

    def fake_run(args, ctx):
        calls.append(args)
        return CommandResult(result={"stages": [], "stopped_at": "claims"}, exit_code=ExitCode.AWAITING_MODEL,
                             run=args.run, generation=1, text="stopped at claims")

    monkeypatch.setattr(seedtrace, "seed_fetcher", fetcher)
    monkeypatch.setattr(seedtrace, "run_handler", fake_run)
    monkeypatch.setattr(seedtrace, "today", lambda: datetime.date(2025, 3, 20))
    runs = tmp_path / "runs"

    def cli(*argv):
        code = main(["--json", "--runs-dir", str(runs), "trace", *argv])
        return code, json.loads(capsys.readouterr().out)

    return cli, transport, calls, runs


def test_trace_url_derives_the_run_and_runs_it(env):
    """Name, topic, subject, window and seed come from the page, and run is called with the flags (11.1, 11.7)."""
    cli, transport, calls, runs = env
    transport.replies[SEED] = [response(200, _page("2025-03-10"), url=SEED)]
    code, out = cli(SEED, "--offline", "--approve-model-calls")
    assert code == ExitCode.AWAITING_MODEL, out["errors"]
    name = "news-example-2025-03-10"
    result = out["result"]
    assert out["command"] == "trace" and out["run"] == name and out["exit_code"] == int(ExitCode.AWAITING_MODEL)
    assert result["name"] == name and result["topic"] == HEADLINE
    assert result["subject"] == "Regional council approves the new harbour plan after"
    assert result["window"] == {"start": "2025-03-03", "end": "2025-03-20"}
    assert result["seed"]["date"] == "2025-03-10" and result["run"]["stopped_at"] == "claims"
    config = tomllib.loads((runs / name / "run.toml").read_text(encoding="utf-8"))
    assert config["run"]["adapter"] == "news" and config["run"]["topic"] == HEADLINE
    assert config["sources"]["include"] == [] and config["seeds"]["urls"] == [SEED]
    assert [(a.run, a.offline, a.approve_model_calls) for a in calls] == [(name, True, True)]
    assert any((runs / name / "cache").iterdir())


def test_trace_url_overrides_and_undated_seed(env):
    """Options override the derived values; an undated seed needs --start (11.1)."""
    cli, transport, calls, runs = env
    undated = "https://www.news.example/world/story"
    transport.replies[undated] = [response(200, _page(None).replace(b"2025/03/10/", b""), url=undated)]
    code, out = cli(undated)
    assert code == ExitCode.USAGE and "seed has no date; give --start" in out["errors"][0]["message"]
    code, out = cli(undated, "--name", "harbour", "--subject", "Harbour plan", "--alias", "the plan",
                    "--start", "2025-02-01", "--end", "2025-02-28")
    assert code == ExitCode.AWAITING_MODEL, out["errors"]
    assert out["result"]["subject"] == "Harbour plan" and out["result"]["aliases"] == ["the plan"]
    assert out["result"]["window"] == {"start": "2025-02-01", "end": "2025-02-28"}
    assert (runs / "harbour" / "run.toml").is_file() and len(calls) == 1


def test_trace_url_usage_errors(env):
    """An unreadable seed and an existing run exit USAGE naming the reason; nothing is run (11.1)."""
    cli, transport, calls, runs = env
    transport.replies["https://www.news.example/robots.txt"] = [
        response(200, b"User-agent: *\nDisallow: /world/\n", {"Content-Type": "text/plain"})]
    code, out = cli(SEED)
    assert code == ExitCode.USAGE and "robots.txt" in out["errors"][0]["message"]
    transport.replies.clear()
    transport.replies[SEED] = [response(404, b"gone", url=SEED)]
    other = "https://www.news.example/world/2025/03/10/story-two"
    transport.replies[other] = [response(404, b"gone", url=other)]
    code, out = cli(other)
    assert code == ExitCode.USAGE and "cannot be read" in out["errors"][0]["message"]
    (runs / "news-example-2025-03-10").mkdir(parents=True)
    transport.replies["https://www.news.example/world/2025/03/10/story-three"] = [
        response(200, _page("2025-03-10"))]
    code, out = cli("https://www.news.example/world/2025/03/10/story-three")
    assert code == ExitCode.USAGE and "news-example-2025-03-10" in out["errors"][0]["message"]
    assert "--name" in out["errors"][0]["message"] and calls == []


def test_trace_url_relevance_options_and_prefilter_counts(env, monkeypatch):
    """--keyword and --no-prefilter reach run.toml, the two prefilter flags exclude each other, and the result
    carries the prefilter skip counts from the completeness record (Requirement 11.8)."""
    from tracehound.collect.completeness import Completeness, save_records  # noqa: PLC0415

    cli, transport, calls, runs = env
    transport.replies[SEED] = [response(200, _page("2025-03-10"), url=SEED) for _ in range(2)]
    code, out = cli(SEED, "--prefilter", "--no-prefilter")
    assert code == ExitCode.USAGE and "not allowed with" in out["errors"][0]["message"] and calls == []

    def fake_run(args, ctx):
        calls.append(args)
        save_records(runs / args.run / "collect", {1: {"a": Completeness(source="a", skipped_prefilter=3),
                                                       "b": Completeness(source="b", skipped_prefilter=9)}})
        return CommandResult(result={"stages": []}, exit_code=ExitCode.OK, run=args.run, generation=1, text="")

    monkeypatch.setattr(seedtrace, "run_handler", fake_run)
    code, out = cli(SEED, "--name", "narrow", "--keyword", "harbour", "--keyword", "council", "--no-prefilter")
    assert code == ExitCode.OK, out["errors"]
    relevance = tomllib.loads((runs / "narrow" / "run.toml").read_text(encoding="utf-8"))["relevance"]
    assert relevance["keywords_any"] == ["harbour", "council"] and relevance["listing_prefilter"] is False
    assert out["result"]["skipped_prefilter"] == {"total": 12, "per_source": {"b": 9, "a": 3}}
    code, out = cli(SEED, "--name", "wide")
    relevance = tomllib.loads((runs / "wide" / "run.toml").read_text(encoding="utf-8"))["relevance"]
    assert relevance["keywords_any"] == [] and relevance["listing_prefilter"] is True
    assert out["result"]["listing_prefilter"] is True


def test_trace_forms_reject_each_others_options(env):
    """The document form still needs exactly one of --id and --url and refuses seed options."""
    cli, _, _, _ = env
    for argv, text in ((("demo",), "one of the arguments --id --url is required"),
                       (("demo", "--id", "a", "--url", "b"), "not allowed with"),
                       (("demo", "--id", "a", "--subject", "S"), "--subject"),
                       ((SEED, "--id", "a"), "--id")):
        code, out = cli(*argv)
        assert code == ExitCode.USAGE and text in out["errors"][0]["message"], (argv, out)


def test_trace_url_end_to_end_builds_outlet_profiles(tmp_path, monkeypatch, capsys):
    """`trace <url>` on an outlet with no profile: the seed outlet and the outlet it links to get automatic
    profiles (or a recorded refusal), the seed outlet's feed is collected, and the limits carry the outlet-scope
    note next to the completeness record (Requirements 11.1, 11.3, 11.7)."""
    from tests.fakes.wayback import article, rss  # noqa: PLC0415
    from tracehound import profiles as profiles_module  # noqa: PLC0415
    from tracehound.collect import fetch as fetch_module  # noqa: PLC0415

    seed = "https://seedpaper.test/news/2025/03/10/harbour"
    other = "https://seedpaper.test/news/2025/03/11/harbour-vote"
    linked = "https://linkedpaper.test/news/2025/03/09/harbour-plan"
    home = (b'<html><head><title>Home | {name}</title>'
            b'<link rel="alternate" type="application/rss+xml" href="/feed.rss"></head><body>x</body></html>')
    clock = FakeClock()
    pages = {
        seed: article("Harbour Board approves the plan", "2025-03-10",
                      [linked, "https://refuser.test/news/x", "https://www.youtube.com/watch?v=1"]),
        "https://seedpaper.test/": home.replace(b"{name}", b"Seed Paper"),
        "https://seedpaper.test/feed.rss": rss([seed, other], "Mon, 10 Mar 2025 10:00:00 +0000"),
        other: article("Harbour Board vote follows", "2025-03-11"),
        "https://linkedpaper.test/": home.replace(b"{name}", b"Linked Paper"),
        "https://linkedpaper.test/feed.rss": rss([linked], "Sun, 09 Mar 2025 10:00:00 +0000"),
        linked: article("Harbour Board plan first reported", "2025-03-09"),
        "https://refuser.test/robots.txt": b"User-agent: *\nDisallow: /\n",
    }
    transport = FakeTransport(clock, {u: [response(200, b, url=u)] for u, b in pages.items()})
    for path in ("/ai.txt", "/.well-known/tdmrep.json", "/news-sitemap.xml", "/sitemap_news.xml"):
        for host in ("seedpaper.test", "linkedpaper.test"):
            transport.replies[f"https://{host}{path}"] = [response(404, b"")]
    monkeypatch.setattr(fetch_module, "UrllibTransport", lambda *a, **k: transport)
    monkeypatch.setattr(fetch_module, "SystemClock", lambda *a, **k: clock)
    registry = tmp_path / "registry"
    registry.mkdir()
    monkeypatch.setattr(profiles_module, "REGISTRY_DIR", registry.resolve())
    monkeypatch.setattr(seedtrace, "today", lambda: datetime.date(2025, 3, 20))
    (tmp_path / "sources").mkdir()
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"

    def cli(*argv):
        code = main(["--json", "--runs-dir", str(runs), *argv])
        return code, json.loads(capsys.readouterr().out)

    code, out = cli("trace", seed, "--subject", "Harbour Board")
    assert code in (ExitCode.OK, ExitCode.PARTIAL, ExitCode.AWAITING_MODEL, ExitCode.NOT_APPROVED), out["errors"]
    name = out["run"]
    run_dir = runs / name
    assert (run_dir / "sources" / "seedpaper_test.toml").is_file()
    assert (run_dir / "sources" / "linkedpaper_test.toml").is_file()
    completeness = json.loads((run_dir / "collect" / "completeness.json").read_text(encoding="utf-8"))
    by_key = completeness["1"]
    seed_outlet = by_key["seedpaper_test"]
    assert seed_outlet["found_by"] == {"listing": 1, "seed": 1} and seed_outlet["read_full"] == 2
    assert [m["method"] for m in seed_outlet["methods"]] == ["rss"]
    assert by_key["linkedpaper_test"]["read_full"] == 1
    refused = by_key["refuser_test"]
    assert refused["access_status"] == "blocked" and "robots" in refused["access_note"]
    assert "youtube_com" not in by_key

    code, ranked = cli("rank", name)
    assert code == ExitCode.OK, ranked["errors"]
    code, exported = cli("export", name)
    assert code == ExitCode.OK, exported["errors"]
    report = json.loads((run_dir / "report" / "report.json").read_text(encoding="utf-8"))
    assert report["limits"]["outlet_scope"]["applies"] is True
    keys = {r["key"] for r in report["limits"]["completeness"]["rows"]}
    assert {"seedpaper_test", "linkedpaper_test", "refuser_test"} <= keys
