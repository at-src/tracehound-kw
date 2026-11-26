"""The call log: every model call's prompt, input, raw response, parsed result and usage.

Each request has a folder ``model/<stage>/<request folder>/`` in the run
folder holding ``prompt.txt``, ``input.json``, ``response.txt``,
``parsed.json`` or ``error.txt``, and ``meta.json`` with the provider, model,
attempt, token counts, timestamp and status (``answered``, ``valid``,
``invalid``, ``error`` for a call that failed and is retried, or ``failed``),
so any score can be audited (Requirements 20.5-20.9). Every attempt, including
one whose call failed, has its ``prompt.txt`` and ``input.json``.

Usage is kept in ``manifest.json`` under ``"usage"``::

    {"generations": {"1": {"stages": {"tone": {...counts}}, "totals": {...counts}}},
     "cumulative": {...counts}}

with counts ``requests``, ``input_tokens``, ``output_tokens``,
``tokens_estimated`` and ``failed_batches``. A stage run again in the same
generation replaces that stage's counts, so a re-run after the agent has
answered does not count the same requests twice. The ``Run`` node gets the
generation's totals (``model_requests``, ``model_input_tokens``,
``model_output_tokens``, ``model_failed_batches``) and the cumulative ones
(``model_requests_total``, ``model_input_tokens_total``,
``model_output_tokens_total``, ``model_failed_batches_total``), the same
values as ``totals`` and ``cumulative`` here. Nothing written here holds a
secret: requests and responses carry none.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tracehound.model.provider import (
    META_NAME,
    RESPONSE_NAME,
    ModelRequest,
    ModelResponse,
    read_json,
    request_dir,
    write_json,
    write_request_files,
)
from tracehound.runs import read_manifest, write_manifest

PARSED_NAME = "parsed.json"
ERROR_NAME = "error.txt"
COUNT_KEYS = ("requests", "input_tokens", "output_tokens", "failed_batches")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def empty_counts() -> dict[str, Any]:
    return {"requests": 0, "input_tokens": 0, "output_tokens": 0, "tokens_estimated": False,
            "failed_batches": 0}


def add_counts(total: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
    for key in COUNT_KEYS:
        total[key] += int(part.get(key, 0))
    total["tokens_estimated"] = bool(total["tokens_estimated"] or part.get("tokens_estimated"))
    return total


class CallLog:
    """Writes the audit files of one stage's model calls and keeps their usage counts."""

    def __init__(self, run_dir: Path, generation: int) -> None:
        self.run_dir = Path(run_dir)
        self.generation = generation
        self._stages: dict[str, dict[str, Any]] = {}
        self.provider: str | None = None
        self.model: str | None = None

    def _counts(self, stage: str) -> dict[str, Any]:
        return self._stages.setdefault(stage, empty_counts())

    def _meta(self, request: ModelRequest, **changes: Any) -> None:
        path = request_dir(self.run_dir, request) / META_NAME
        meta = read_json(path)
        meta.update({"request_id": request.request_id, "stage": request.stage, "attempt": request.attempt,
                     "generation": self.generation})
        meta.update(changes)
        write_json(path, meta)

    def record(self, request: ModelRequest, response: ModelResponse) -> None:
        """Write prompt, input, raw response and meta (status ``answered``), and count the call."""
        folder = write_request_files(self.run_dir, request)
        (folder / RESPONSE_NAME).write_text(response.raw_text, encoding="utf-8")
        self._meta(request, provider=response.provider, model=response.model,
                   input_tokens=response.input_tokens, output_tokens=response.output_tokens,
                   tokens_estimated=response.tokens_estimated, recorded_at=_now(), status="answered")
        counts = self._counts(request.stage)
        counts["requests"] += 1
        counts["input_tokens"] += response.input_tokens or 0
        counts["output_tokens"] += response.output_tokens or 0
        if response.tokens_estimated or response.input_tokens is None or response.output_tokens is None:
            counts["tokens_estimated"] = True
        self.provider = response.provider
        self.model = response.model

    def parsed(self, request: ModelRequest, parsed: Any) -> None:
        """Write the validated result to ``parsed.json``; status ``valid``."""
        folder = request_dir(self.run_dir, request)
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / PARSED_NAME, parsed)
        self._meta(request, status="valid")

    def invalid(self, request: ModelRequest, error: str) -> None:
        """Write why the response failed validation to ``error.txt``; status ``invalid``."""
        folder = write_request_files(self.run_dir, request)
        (folder / ERROR_NAME).write_text(f"{error}\n", encoding="utf-8")
        self._meta(request, status="invalid")

    def error(self, request: ModelRequest, error: str) -> None:
        """Record an attempt whose call failed (no response) with its prompt, input and ``error.txt``; status
        ``error``. The attempt is retried, so the batch is not counted as failed."""
        folder = write_request_files(self.run_dir, request)
        (folder / ERROR_NAME).write_text(f"{error}\n", encoding="utf-8")
        self._meta(request, status="error", recorded_at=_now())

    def failed(self, request: ModelRequest, error: str) -> None:
        """Record the batch of ``request`` as failed (no valid answer after its attempts); status ``failed``."""
        folder = write_request_files(self.run_dir, request)
        (folder / ERROR_NAME).write_text(f"{error}\n", encoding="utf-8")
        self._meta(request, status="failed", recorded_at=_now())
        self._counts(request.stage)["failed_batches"] += 1

    def usage(self) -> dict[str, Any]:
        """Store this log's counts in ``manifest.json`` and return the ``Run`` node's model properties."""
        manifest = read_manifest(self.run_dir)
        usage = manifest.setdefault("usage", {})
        generations = usage.setdefault("generations", {})
        entry = generations.setdefault(str(self.generation), {})
        stages = entry.setdefault("stages", {})
        for stage, counts in self._stages.items():
            stages[stage] = dict(counts)
        if self.provider is not None:
            entry["model_provider"] = self.provider
            entry["model_name"] = self.model
        totals = empty_counts()
        for counts in stages.values():
            add_counts(totals, counts)
        entry["totals"] = totals
        cumulative = empty_counts()
        for gen_entry in generations.values():
            add_counts(cumulative, gen_entry.get("totals", empty_counts()))
        usage["cumulative"] = cumulative
        write_manifest(self.run_dir, manifest)
        return {
            "model_provider": entry.get("model_provider"),
            "model_name": entry.get("model_name"),
            "model_requests": totals["requests"],
            "model_input_tokens": totals["input_tokens"],
            "model_output_tokens": totals["output_tokens"],
            "model_tokens_estimated": totals["tokens_estimated"],
            "model_requests_total": cumulative["requests"],
            "model_input_tokens_total": cumulative["input_tokens"],
            "model_output_tokens_total": cumulative["output_tokens"],
            "model_failed_batches": totals["failed_batches"],
            "model_failed_batches_total": cumulative["failed_batches"],
        }
