"""Exit codes, exception types and the mapping from exceptions to exit codes.

Every subcommand ends through this module, so a given failure gives the same
exit code and error code whichever subcommand met it.
"""

from __future__ import annotations

import enum


class ExitCode(enum.IntEnum):
    """Process exit codes of the CLI."""

    OK = 0              # stage finished
    ERROR = 1           # runtime failure (unexpected exception, store failure)
    USAGE = 2           # bad arguments, invalid run.toml or source profile, adapter mismatch, stage out of order
    AWAITING_MODEL = 3  # agent provider wrote requests that need answers
    PARTIAL = 4         # stage finished; some model batches failed or a source's budget or cap was reached
    LOCKED = 5          # the run's .rl file is held by another process
    NOT_APPROVED = 6    # a paid model call was planned without --approve-model-calls


class TracehoundError(Exception):
    """Base of every error tracehound raises on purpose.

    ``code`` is the machine-readable error code placed in the JSON envelope,
    for example ``"config.window"``. Subclasses set a default code.
    """

    default_code = "error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code


class UsageError(TracehoundError):
    """Invalid arguments or configuration, adapter mismatch, or a stage run out of order.

    ``field`` names the first invalid field when there is one.
    """

    default_code = "usage"

    def __init__(self, message: str, *, code: str | None = None, field: str | None = None) -> None:
        super().__init__(message, code=code)
        self.field = field


class AwaitingModel(TracehoundError):
    """The agent provider wrote model requests that still need answers."""

    default_code = "model.awaiting"


class NotApproved(TracehoundError):
    """A paid model call was planned without ``--approve-model-calls``."""

    default_code = "model.not_approved"


class StoreError(TracehoundError):
    """The graph store failed. Re-exported by ``tracehound.graph.interface``.

    ``status`` carries the status code the backend reported (for Relate, the
    GQL status), or ``None`` when it reported none.
    """

    default_code = "store.error"

    def __init__(self, message: str, *, code: str | None = None, status: str | None = None) -> None:
        super().__init__(message, code=code)
        self.status = status


class StoreLocked(TracehoundError):
    """The run's ``.rl`` file is held by another process. Re-exported by ``tracehound.graph.interface``."""

    default_code = "store.locked"


# The one mapping from exception types to exit codes. Checked in order with
# isinstance, so a subclass maps like its nearest listed ancestor.
EXIT_CODES: tuple[tuple[type[BaseException], ExitCode], ...] = (
    (UsageError, ExitCode.USAGE),
    (AwaitingModel, ExitCode.AWAITING_MODEL),
    (NotApproved, ExitCode.NOT_APPROVED),
    (StoreLocked, ExitCode.LOCKED),
    (StoreError, ExitCode.ERROR),
    (TracehoundError, ExitCode.ERROR),
)

UNEXPECTED_CODE = "internal"


def exit_code_for(exc: BaseException) -> ExitCode:
    """Return the exit code for an exception; anything unlisted is ``ERROR``."""
    for exc_type, exit_code in EXIT_CODES:
        if isinstance(exc, exc_type):
            return exit_code
    return ExitCode.ERROR


def error_entry(exc: BaseException) -> dict[str, str]:
    """Return the ``{"code", "message"}`` entry for the envelope's ``errors`` list."""
    if isinstance(exc, TracehoundError):
        return {"code": exc.code, "message": exc.message}
    detail = str(exc)
    message = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
    return {"code": UNEXPECTED_CODE, "message": message}
