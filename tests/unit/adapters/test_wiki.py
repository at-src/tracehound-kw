"""The Wikipedia adapter on synthetic article pages (outline spec more-adapters, Requirement 3)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from tracehound.cli import main
from tracehound.collect import fetch
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path

PROFILE = Path(__file__).resolve().parents[3] / "sources" / "wikipedia_en.toml"



def page(title: str, other: str, refs: list[str]) -> bytes:
    filler = " ".join(f"{title[:4]}{i}" for i in range(120))   # distinct text, so no page is a near copy
    items = "".join(f'<li><a class="external text" href="{r}">source</a></li>' for r in refs)
    return f"""<html><body><h1 id="firstHeading">{title}</h1>
<div class="mw-parser-output"><p>The Transformer is a model.<sup class="reference">[1]</sup> {filler}.</p>
<p>See <a href="/wiki/{other}">{other}</a>.</p><ol class="references">{items}</ol></div>
<ul><li id="footer-info-lastmod"> This page was last edited on 3 November 2026, at 10:00</li></ul>
</body></html>""".encode()


PAGES = {"/wiki/Transformer_(deep_learning)": page("Transformer (deep learning)", "Attention_(machine_learning)",
                                                   ["https://arxiv.org/abs/1706.03762", "https://example.org/a"]),
         "/wiki/Attention_(machine_learning)": page("Attention (machine learning)", "Transformer_(deep_learning)",
                                                    ["https://arxiv.org/abs/1409.0473"])}


class FakeWiki:
    def get(self, url, *, headers, max_bytes, max_redirects, timeout):  # noqa: ANN001, ANN201, ARG002
        from urllib.parse import urlsplit  # noqa: PLC0415

        path = urlsplit(url).path
        if path == "/robots.txt":
            return fetch.TransportResponse(200, {"content-type": "text/plain"}, b"User-agent: *\nDisallow: /w/\n",
                                           url, False, 0)
        body = PAGES.get(path)
        if body is None:
            return fetch.TransportResponse(404, {}, b"", url, False, 0)
        return fetch.TransportResponse(200, {"content-type": "text/html"}, body, url, False, 0)


def test_wiki_run_links_articles_and_reference_hosts(tmp_path, monkeypatch, capsys):
    """Requirement 3.1: each reference link is a citation; links between collected articles join them."""
    monkeypatch.setattr(fetch, "UrllibTransport", FakeWiki)
    monkeypatch.setattr(fetch.SystemClock, "sleep", lambda self, s: None)
    (tmp_path / "sources").mkdir()
    shutil.copy(PROFILE, tmp_path / "sources" / "wikipedia_en.toml")
    (tmp_path / "base.toml").write_text('[model]\nprovider = "fake"\n\n[adapter]\nseeds = ["Transformer (deep '
                                        'learning)", "Attention (machine learning)"]\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"
    for argv in (("init", "w", "--from-config", str(tmp_path / "base.toml"), "--adapter", "wiki", "--topic", "t",
                  "--subject", "Transformer", "--start", "2026-01-01", "--end", "2026-12-31",
                  "--sources", "wikipedia_en"), ("run", "w")):
        code = main(["--json", "--runs-dir", str(runs), *argv])
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.OK, envelope
    store = open_store(graph_path(runs / "w"), read_only=True)
    try:
        rels = [dict(r["properties"]) | {"type": r["type"], "to": r["to_key"]} for r in store.read("graph_relationships")]
        nodes = [dict(n["properties"]) | {"label": n["label"]} for n in store.read("graph_nodes")]
    finally:
        store.close()
    docs = [n for n in nodes if n["label"] == "Document" and n.get("counted")]
    assert sorted(d["headline"] for d in docs) == ["Attention (machine learning)", "Transformer (deep learning)"]
    assert all(d["date"] == "2026-11-03" for d in docs)
    cites = [r for r in rels if r["type"] == "CITES"]
    assert sum(r["resolution"] == "url" for r in cites) == 2          # the two articles link each other
    assert {r["to"] for r in cites if r["resolution"] == "host"} == {"site_arxiv_org", "site_example_org"}