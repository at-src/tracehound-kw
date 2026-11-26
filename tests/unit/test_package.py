"""Sanity checks for the installed package and its layout."""

import importlib
from importlib.metadata import version

import tracehound


def test_package_exposes_installed_version():
    """The package imports and reports the installed version (Requirement 1.14)."""
    assert tracehound.__version__ == version("tracehound")


def test_subpackages_import():
    """Every subpackage of the layout imports (Requirement 1.14)."""
    for name in ("cli", "errors", "config", "graph", "collect", "analyse",
                 "model", "adapters", "report", "skill"):
        importlib.import_module(f"tracehound.{name}")
