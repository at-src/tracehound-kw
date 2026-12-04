"""The outlet registry of shipped news profiles (Requirements 11.2, 11.6)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.report.test_export import full_graph, report_of
from tracehound.config import SourcesSettings, check_run_sources
from tracehound.errors import UsageError
from tracehound.graph.interface import open_store
from tracehound.profiles import (
    REGISTRY_DIR,
    load_run_profiles,
    registry_checks,
    registry_keys,
    run_include,
)
from tracehound.report import build
from tracehound.report import export

VALID = """\
key = "{key}"
name = "Demo Post"
adapter = "news"
kind = "newspaper"
domains = ["{domain}"]

[discovery]
rss = ["https://{domain}/feed"]

[access]
status = "open"
"""


def test_every_registry_profile_loads_and_passes_the_check():
    """Requirement 11.2: at least 20 shipped news profiles, each passing the shared and news checks."""
    checks = registry_checks()
    assert len(checks) >= 20
    bad = {k: [str(p) for p in c.problems] for k, c in checks.items() if not c.ok}
    assert not bad
    assert all(c.profile.adapter == "news" for c in checks.values())
    assert all(c.profile.region in ("US", "Europe", "global") for c in checks.values())
    assert "theguardian" not in checks and not any("theguardian.com" in c.profile.domains for c in checks.values())


def test_registry_ships_as_package_data():
    """Requirement 11.2: the registry folder is declared as package data."""
    pyproject = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"sources/news/*.toml"' in pyproject
    assert REGISTRY_DIR.is_dir()


def test_news_run_with_empty_include_resolves_to_registry_keys(tmp_path):
    """Requirement 11.2: an empty sources.include in a news run means every registry profile."""
    profiles = load_run_profiles(tmp_path, None)
    keys = run_include((), "news", profiles)
    assert list(keys) == sorted(registry_checks()) == registry_keys(profiles)


def test_explicit_include_is_unchanged_and_registry_keys_can_be_named(tmp_path):
    """Requirement 11.2: an explicit include is used as given; a registry key is accepted by name."""
    (tmp_path / "demo_post.toml").write_text(VALID.format(key="demo_post", domain="demopost.test"), encoding="utf-8")
    profiles = load_run_profiles(tmp_path, None)
    assert run_include(("demo_post",), "news", profiles) == ("demo_post",)
    assert run_include((), "papers", profiles) == ()
    key = sorted(registry_checks())[0]
    for include in (("demo_post", key), ("demo_post",)):
        config = SimpleNamespace(adapter="news", sources=SourcesSettings(include, tmp_path))
        check_run_sources(config)
    with pytest.raises(UsageError):
        check_run_sources(SimpleNamespace(adapter="news", sources=SourcesSettings(("nosuch",), tmp_path)))


def test_folder_profile_takes_precedence_over_a_registry_profile_with_its_domain(tmp_path):
    """Requirement 11.2: a profile in the run's folder wins over the registry profile for the same domain."""
    key = sorted(registry_checks())[0]
    domain = registry_checks()[key].profile.domains[0]
    (tmp_path / "mine.toml").write_text(VALID.format(key="mine", domain=domain), encoding="utf-8")
    profiles = load_run_profiles(tmp_path, None)
    assert "mine" in profiles and key not in profiles


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    yield s
    s.close()


@pytest.mark.parametrize("domain,shown", [("news", True), ("papers", False)])
def test_outlet_scope_limit_appears_for_news_runs(store, domain, shown):
    """Requirement 11.6: a news report's limits state that outlets neither in the registry nor linked from the
    collected stories were not searched; other domains do not show it."""
    full_graph(store)
    report = json.loads(json.dumps(report_of(store)))
    text = export.fnd.load_text()
    report["limits"] = export.build_limits(store, {"domain": domain}, [], {}, text)
    assert report["limits"]["outlet_scope"]["applies"] is shown
    lines = [line for line in build.view_limits(build.build_view(report, text)) if "were not searched" in line]
    assert bool(lines) is shown


def test_sources_check_checks_the_registry(capsys, tmp_path):
    """Requirement 11.2: `sources --check` checks the registry profiles along with the profiles folder."""
    from tracehound.cli import main
    from tracehound.profiles import sources_command

    (tmp_path / "demo_post.toml").write_text(VALID.format(key="demo_post", domain="demopost.test"), encoding="utf-8")
    code = main(["--json", "--sources-dir", str(tmp_path), "sources", "--check"],
                commands={"sources": sources_command()})
    envelope = json.loads(capsys.readouterr().out)
    checked = {c["key"] for c in envelope["result"]["checked"]}
    assert code == 0 and envelope["result"]["problems"] == []
    assert checked == {"demo_post", *registry_checks()}
