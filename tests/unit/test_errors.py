"""Unit tests for exit codes and the mapping from exceptions to exit codes."""

import pytest

from tracehound.errors import (
    EXIT_CODES,
    UNEXPECTED_CODE,
    AwaitingModel,
    ExitCode,
    NotApproved,
    StoreError,
    StoreLocked,
    TracehoundError,
    UsageError,
    error_entry,
    exit_code_for,
)


def test_exit_code_values_are_the_documented_numbers():
    """Each outcome has its documented exit code number (Requirement 1.5)."""
    assert {code.name: int(code) for code in ExitCode} == {
        "OK": 0,
        "ERROR": 1,
        "USAGE": 2,
        "AWAITING_MODEL": 3,
        "PARTIAL": 4,
        "LOCKED": 5,
        "NOT_APPROVED": 6,
    }


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (UsageError("bad"), ExitCode.USAGE),
        (AwaitingModel("waiting"), ExitCode.AWAITING_MODEL),
        (NotApproved("paid"), ExitCode.NOT_APPROVED),
        (StoreLocked("held"), ExitCode.LOCKED),
        (StoreError("broken"), ExitCode.ERROR),
        (TracehoundError("failed"), ExitCode.ERROR),
        (RuntimeError("boom"), ExitCode.ERROR),
        (KeyError("missing"), ExitCode.ERROR),
    ],
)
def test_exceptions_map_to_documented_exit_codes(exc, expected):
    """Each exception type maps to the exit code of its outcome; anything else is ERROR (Requirement 1.5)."""
    assert exit_code_for(exc) is expected


def test_subclass_maps_like_its_nearest_listed_ancestor():
    """A subclass of a listed error maps to that error's exit code (Requirement 1.5)."""

    class WindowError(UsageError):
        pass

    class OtherLock(StoreLocked):
        pass

    assert exit_code_for(WindowError("bad window")) is ExitCode.USAGE
    assert exit_code_for(OtherLock("held")) is ExitCode.LOCKED


def test_mapping_lists_only_tracehound_errors():
    """Every listed type is a tracehound error, so unexpected exceptions fall through to ERROR (Requirement 1.5)."""
    assert all(issubclass(exc_type, TracehoundError) for exc_type, _ in EXIT_CODES)


def test_error_entry_carries_code_and_message():
    """An error entry has an error code and a message; a given code overrides the default (Requirement 1.3)."""
    assert error_entry(UsageError("window end is before start", code="config.window")) == {
        "code": "config.window",
        "message": "window end is before start",
    }
    assert error_entry(AwaitingModel("3 batches pending")) == {
        "code": "model.awaiting",
        "message": "3 batches pending",
    }


def test_usage_error_keeps_the_invalid_field():
    """A usage error records the first invalid field (Requirement 1.6)."""
    exc = UsageError("must be a date", code="config.window", field="window.start")
    assert exc.field == "window.start"
    assert exc.code == "config.window"


def test_error_entry_for_unexpected_exception():
    """An unexpected exception gets the internal code and names its type (Requirement 1.3)."""
    assert error_entry(ValueError("bad value")) == {"code": UNEXPECTED_CODE, "message": "ValueError: bad value"}
    assert error_entry(ValueError()) == {"code": UNEXPECTED_CODE, "message": "ValueError"}
