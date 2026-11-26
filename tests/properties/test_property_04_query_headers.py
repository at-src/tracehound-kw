"""Property 4: query headers match bodies.

For every ``.cypher`` file, the parameters declared in its header equal the
``$names`` used in its body, and no Python module contains Cypher text.

Validates: Requirements 3.3, 3.5.
"""

# tracehound-v1 Property 4: Query headers match bodies

from __future__ import annotations

import ast
import re
import string
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.errors import StoreError
from tracehound.graph.interface import QueryLoader, check_params, parse_header

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "tracehound"
QUERIES = PACKAGE / "graph" / "queries"

_PARAM = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")

# Cypher clause shapes, matched case-sensitively so prose such as "match" or
# "return" in a docstring does not count.
CYPHER_PATTERNS = [
    re.compile(p)
    for p in (
        r"\b(?:OPTIONAL\s+)?MATCH\s*\(",
        r"\bMERGE\s*\(",
        r"\bCREATE\s*\(",
        r"\bCREATE\s+(?:CONSTRAINT|(?:FULLTEXT\s+|VECTOR\s+|RANGE\s+|TEXT\s+)?INDEX)\b",
        r"\bDROP\s+(?:CONSTRAINT|INDEX)\b",
        r"\bUNWIND\s+\S+\s+AS\s+[A-Za-z_]",
        r"\bRETURN\s+(?:DISTINCT\s+)?[A-Za-z_(*]",
        r"\bDETACH\s+DELETE\b",
        r"\bSET\s+[A-Za-z_]\w*(?:\.\w+\s*=|\s*\+=)",
        r"\bCALL\s*\{",
        r"\bCALL\s+[A-Za-z_]\w*\.\w+",
    )
]


def body_params(text: str) -> set[str]:
    """The ``$names`` used in a query body, ignoring ``//`` comments and quoted text."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif ch in "'\"`":
            i += 1
            while i < n and text[i] != ch:
                i += 2 if text[i] == "\\" else 1
            i += 1
        else:
            out.append(ch)
            i += 1
    return set(_PARAM.findall("".join(out)))


def looks_like_cypher(text: str) -> bool:
    return any(p.search(text) for p in CYPHER_PATTERNS)


def query_files() -> list[Path]:
    return sorted(QUERIES.rglob("*.cypher"))


def python_modules() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts)


# --- Real files --------------------------------------------------------------


def test_query_files_exist() -> None:
    """The scan below covers real query and schema files (Requirement 3.5)."""
    files = query_files()
    assert any(p.parent == QUERIES for p in files)
    assert any(p.parent.name == "schema" for p in files)


@pytest.mark.parametrize("path", query_files(), ids=lambda p: p.relative_to(QUERIES).as_posix())
def test_real_header_params_equal_body_params(path: Path) -> None:
    """Each query file's header ``params:`` set equals the ``$names`` in its body.

    Validates: Requirements 3.3, 3.5.
    """
    text = path.read_text(encoding="utf-8")
    info = parse_header(path.stem, text)
    assert set(info.params) == body_params(text), path.name
    # The body is Cypher, so the module scan's detector would see it.
    assert looks_like_cypher(text), path.name


def test_loader_headers_agree_with_files() -> None:
    """The loader's list and schema views report the same params as the bodies (Requirement 3.3)."""
    loader = QueryLoader(QUERIES)
    for info in loader.list():
        assert set(info.params) == body_params((QUERIES / f"{info.name}.cypher").read_text(encoding="utf-8"))
    for info, text in loader.schema():
        assert set(info.params) == body_params(text)


@pytest.mark.parametrize("path", python_modules(), ids=lambda p: p.relative_to(PACKAGE).as_posix())
def test_no_python_module_contains_cypher(path: Path) -> None:
    """No string in any tracehound Python module is Cypher text.

    Validates: Requirements 3.5.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    hits = [
        (node.lineno, node.value[:60])
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and looks_like_cypher(node.value)
    ]
    assert hits == [], f"{path.relative_to(PACKAGE)} holds Cypher text at {hits}"


# --- Generated headers and bodies --------------------------------------------

names = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,8}", fullmatch=True)
noise = st.text(string.ascii_letters + " ", max_size=10)


@st.composite
def queries(draw) -> tuple[str, set[str]]:
    """A query file whose body uses a generated set of parameters, declared in its header.

    Comments and string literals in the body hold ``$decoy`` names that are not parameters.
    """
    used = draw(st.sets(names, max_size=5))
    decoys = draw(st.lists(names, max_size=3))
    if used:
        sep = draw(st.sampled_from([", ", ",", " ", " , "]))
        params_line = sep.join(f"${p}" for p in draw(st.permutations(sorted(used))))
    else:
        params_line = draw(st.sampled_from(["none", "None", ""]))
    mode = draw(st.sampled_from(["read", "write"]))
    lines = [f"// returns: {draw(noise)}x", f"// params: {params_line}", f"// mode: {mode}", "MATCH (n)"]
    for p in sorted(used):
        lines.append(f"WHERE n.{p} = ${p}")
        if draw(st.booleans()):
            lines.append(f"  AND n.again = ${p}")
    for d in decoys:
        lines.append(draw(st.sampled_from([
            f"// note: ${d}z",
            f"  AND n.label <> '${d}z'",
            f'  AND n.label <> "${d}z"',
            f"  AND n.`${d}z` IS NULL",
        ])))
    lines.append("RETURN n")
    return "\n".join(lines) + "\n", used


@settings(max_examples=200, deadline=None)
@given(query=queries(), extra=names)
def test_generated_header_matches_body(query: tuple[str, set[str]], extra: str) -> None:
    """The header's declared set equals the body's ``$names``, and only that set passes the check.

    Validates: Requirements 3.3, 3.5.
    """
    text, used = query
    info = parse_header("generated", text)
    assert set(info.params) == used == body_params(text)
    assert looks_like_cypher(text)

    check_params(info, {p: 1 for p in used})

    if extra not in used:
        with pytest.raises(StoreError) as err:
            check_params(info, {**{p: 1 for p in used}, extra: 1})
        assert f"extra ${extra}" in str(err.value)
    if used:
        gone = sorted(used)[0]
        with pytest.raises(StoreError) as err:
            check_params(info, {p: 1 for p in used if p != gone})
        assert f"missing ${gone}" in str(err.value)


clause = st.sampled_from([
    "MATCH (d:Document) RETURN d.id AS id",
    "OPTIONAL MATCH (a)-[:CITES]->(b)",
    "MERGE (s:Source {key: r.key})",
    "UNWIND $rows AS r",
    "CREATE INDEX x IF NOT EXISTS FOR (d:Document) ON (d.id)",
    "SET d.tone = r.tone",
    "MATCH (n) DETACH DELETE n",
])


@settings(max_examples=100, deadline=None)
@given(before=noise, cypher=clause, after=noise)
def test_scan_detects_cypher_in_string_literals(before: str, cypher: str, after: str) -> None:
    """A Python string holding a Cypher clause is found by the module scan (Requirement 3.5)."""
    source = f"QUERY = {before + ' ' + cypher + ' ' + after!r}\n"
    tree = ast.parse(source)
    assert any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and looks_like_cypher(node.value)
        for node in ast.walk(tree)
    )
