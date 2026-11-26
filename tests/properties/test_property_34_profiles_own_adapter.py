"""Property 34: for any profile and any registered adapter other than the one it names,
loading a run that includes the profile fails with USAGE.

The profile loader passes each profile to the profile check of the adapter it
names and to no other adapter, and a run whose ``run.adapter`` differs from an
included profile's adapter is refused with USAGE, naming the profile and both
adapters. Profiles are synthetic, with ``.test`` domains.

Validates: Requirements 2.6, 14.5.
"""

# tracehound-v1 Property 34: Profiles are checked by their own adapter

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.config import check_run_sources, parse_run_config
from tracehound.errors import ExitCode, UsageError, exit_code_for
from tracehound.profiles import check_profiles

ADAPTER_POOL = ("alpha", "beta", "gamma", "delta", "epsilon")


class RecordingAdapter:
    """Accepts any profile and settings table, and records each profile file it is asked to check."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.domain = name
        self.checked: list[str] = []

    def check_profile(self, raw, path):
        self.checked.append(Path(path).stem)
        return []

    def check_settings(self, raw):
        return []


PROFILE = """\
key = "{key}"
name = "Sample Source {key}"
adapter = "{adapter}"
kind = "newspaper"
domains = ["{key}.test"]

[access]
status = "open"
"""


@st.composite
def _setup(draw):
    names = draw(st.lists(st.sampled_from(ADAPTER_POOL), min_size=2, max_size=len(ADAPTER_POOL), unique=True))
    count = draw(st.integers(1, 6))
    keys = [f"src{i}" for i in range(count)]
    profiles = {key: draw(st.sampled_from(names)) for key in keys}
    run_adapter = draw(st.sampled_from(names))
    return names, profiles, run_adapter


def _run_data(adapter: str, include: list[str]) -> dict:
    return {
        "run": {"name": "demo", "adapter": adapter, "topic": "Coverage of a sample subject"},
        "subject": {"name": "Sample Subject"},
        "window": {"start": datetime.date(2025, 3, 1), "end": datetime.date(2025, 3, 31)},
        "sources": {"include": include},
    }


@settings(max_examples=100, deadline=None)
@given(_setup())
def test_profiles_are_checked_by_their_own_adapter(setup):
    """Each profile goes to its own adapter's check only, and a run including a profile
    for another adapter is refused with USAGE naming both adapters (Requirements 2.6, 14.5)."""
    names, profiles, run_adapter = setup
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        folder = base / "sources"
        folder.mkdir()
        for key, adapter in profiles.items():
            (folder / f"{key}.toml").write_text(PROFILE.format(key=key, adapter=adapter), encoding="utf-8")
        adapters = {name: RecordingAdapter(name) for name in names}
        lookup = adapters.get

        checks = check_profiles(folder, adapters=lookup)

        # Requirement 14.5: every profile was checked exactly once, by the adapter it names.
        assert all(check.ok for check in checks.values())
        for name, adapter in adapters.items():
            assert sorted(adapter.checked) == sorted(k for k, a in profiles.items() if a == name)

        # Requirement 2.6: a run including a profile for another adapter is refused.
        for key, profile_adapter in profiles.items():
            config = parse_run_config(_run_data(run_adapter, [key]), base_dir=base, adapters=lookup)
            if profile_adapter == run_adapter:
                check_run_sources(config, folder, adapters=lookup)
                continue
            with pytest.raises(UsageError) as caught:
                check_run_sources(config, folder, adapters=lookup)
            assert exit_code_for(caught.value) == ExitCode.USAGE
            assert caught.value.field == "sources.include"
            message = caught.value.message
            assert repr(key) in message
            assert repr(run_adapter) in message
            assert repr(profile_adapter) in message

        # Including every profile is accepted exactly when they all use run.adapter.
        config = parse_run_config(_run_data(run_adapter, list(profiles)), base_dir=base, adapters=lookup)
        if all(a == run_adapter for a in profiles.values()):
            check_run_sources(config, folder, adapters=lookup)
        else:
            with pytest.raises(UsageError):
                check_run_sources(config, folder, adapters=lookup)
