"""Quoted-data delimiting and prompt loading.

Fetched text that goes into a prompt is wrapped once in ``DATA_OPEN`` and
``DATA_CLOSE`` and introduced by the system prompt as quoted material, which
the model must treat as data. Any marker, or the bare ``QUOTED_DATA`` token,
found inside the quoted text is replaced with a neutral placeholder before the
text is serialised, so quoted text cannot close the block early or open a new
one (Requirements 21.1-21.3).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from importlib import resources

DATA_OPEN = "<<<QUOTED_DATA"
DATA_CLOSE = "QUOTED_DATA>>>"
MARKER_TOKEN = "QUOTED_DATA"
PLACEHOLDER = "[marker removed]"

PROMPT_PACKAGE = "tracehound.model"
PROMPT_DIR = "prompts"


def neutralise(text: str) -> str:
    """Return ``text`` with every marker and every ``QUOTED_DATA`` token replaced by ``PLACEHOLDER``."""
    while MARKER_TOKEN in text:
        for marker in (DATA_OPEN, DATA_CLOSE, MARKER_TOKEN):
            text = text.replace(marker, PLACEHOLDER)
    return text


def _clean(value: str | Sequence[str]) -> str | list[str]:
    if isinstance(value, (list, tuple)):
        return [neutralise(str(v)) for v in value]
    return neutralise(str(value))


def delimit(items: Sequence[Mapping[str, str | Sequence[str]]]) -> str:
    """Serialise ``items`` as JSON between ``DATA_OPEN`` and ``DATA_CLOSE``.

    A value is a string or a list of strings (the sample sentences of a claim
    group). Keys and values are neutralised first, so each marker appears
    exactly once in the result: ``DATA_OPEN`` on the first line and
    ``DATA_CLOSE`` on the last.
    """
    clean = [{neutralise(str(k)): _clean(v) for k, v in item.items()} for item in items]
    body = json.dumps(clean, ensure_ascii=False, sort_keys=True)
    return f"{DATA_OPEN}\n{body}\n{DATA_CLOSE}"


def load_prompt(name: str) -> str:
    """Return the packaged prompt template ``prompts/<name>.txt``, for example ``"tone.system"``."""
    path = resources.files(PROMPT_PACKAGE).joinpath(PROMPT_DIR, f"{name}.txt")
    return path.read_text(encoding="utf-8")
