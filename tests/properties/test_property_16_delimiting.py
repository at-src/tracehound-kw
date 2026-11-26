"""Property 16: quoted text cannot close or reopen the data block.

Validates: Requirements 21.3.
"""

# tracehound-v1 Property 16: Delimiting cannot be escaped

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.model.delimit import DATA_CLOSE, DATA_OPEN, MARKER_TOKEN, delimit, neutralise

FRAGMENTS = [DATA_OPEN, DATA_CLOSE, MARKER_TOKEN, "<<<", ">>>", "QUOTED_", "_DATA", "QUOTED", "DATA",
             "<<<QUOTED", "DATA>>>", "\n", '"', "\\"]

texts = st.lists(st.one_of(st.sampled_from(FRAGMENTS), st.text(max_size=8)), max_size=10).map("".join)
items = st.lists(st.dictionaries(texts, texts, max_size=4), max_size=6)


@settings(max_examples=100)
@given(items)
def test_delimiting_cannot_be_escaped(batch):
    out = delimit(batch)
    assert out.startswith(DATA_OPEN + "\n")
    assert out.endswith("\n" + DATA_CLOSE)
    assert out.count(DATA_OPEN) == 1
    assert out.count(DATA_CLOSE) == 1
    assert out.count(MARKER_TOKEN) == 2
    body = out[len(DATA_OPEN) + 1:-(len(DATA_CLOSE) + 1)]
    expected = [{neutralise(k): neutralise(v) for k, v in item.items()} for item in batch]
    assert json.loads(body) == expected
