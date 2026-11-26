"""``tracehound serve``: local HTTP serving of a report folder (Requirements 31.1-31.7, 30.1-30.10)."""

from __future__ import annotations

import http.client
import json
import os
import threading

import pytest

from tracehound import cli
from tracehound.report import serve


def _report(root, *, engine=True):
    root.mkdir(parents=True)
    (root / "index.html").write_text("<!DOCTYPE html><title>r</title>", encoding="utf-8")
    (root / "explorer.html").write_text("<!DOCTYPE html><title>e</title>", encoding="utf-8")
    (root / "app.js").write_text("console.log(1);", encoding="utf-8")
    (root / "style.css").write_text("body{}", encoding="utf-8")
    (root / "graph.json").write_text("{}", encoding="utf-8")
    (root / "articles").mkdir()
    (root / "articles" / "a1.html").write_text("<p>a1</p>", encoding="utf-8")
    if engine:
        vendor = root / "vendor" / "relate"
        (vendor / "snippets" / "x" / "js").mkdir(parents=True)
        (vendor / "relate.js").write_text("export default 1;", encoding="utf-8")
        (vendor / "trap.js").write_text("export const t = 1;", encoding="utf-8")
        (vendor / "relate_bg.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00")
        (vendor / "snippets" / "x" / "js" / "opfs.js").write_text("", encoding="utf-8")
    return root


@pytest.fixture
def served(tmp_path):
    root = _report(tmp_path / "runs" / "demo" / "report")
    (tmp_path / "secret.txt").write_text("outside", encoding="utf-8")
    server = serve.make_server(root, port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield server, root
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(server, path, method="GET"):
    host, port = server.server_address[:2]
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request(method, path)
        response = conn.getresponse()
        return response.status, response.getheader("Content-Type"), response.read()
    finally:
        conn.close()


@pytest.mark.parametrize(("path", "ctype"), [
    ("/", "text/html; charset=utf-8"),
    ("/index.html", "text/html; charset=utf-8"),
    ("/app.js", "text/javascript; charset=utf-8"),
    ("/style.css", "text/css; charset=utf-8"),
    ("/graph.json", "application/json"),
    ("/vendor/relate/relate_bg.wasm", "application/wasm"),
    ("/articles/a1.html?x=1", "text/html; charset=utf-8"),
])
def test_files_are_served_with_their_content_types(served, path, ctype):
    """Report files are served with fixed content types, application/wasm for .wasm (Requirements 31.1-31.7)."""
    server, _ = served
    status, got, _ = _get(server, path)
    assert (status, got) == (200, ctype)


@pytest.mark.parametrize("path", [
    "/../secret.txt", "/articles/../../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt",
    "/..\\secret.txt", "/C:/Windows/win.ini", "//etc/passwd/../../secret.txt", "/articles/", "/vendor",
    "/missing.html", "/index.html%00.js",
])
def test_paths_outside_the_folder_and_folders_are_refused(served, path):
    """Paths with .., drive parts, backslashes or NUL bytes, missing files and folders give 404; no folder is
    listed (Requirements 31.1-31.7)."""
    server, _ = served
    status, _, body = _get(server, path)
    assert status == 404
    assert b"outside" not in body and b"a1.html" not in body


def test_symlink_out_of_the_folder_is_refused(served, tmp_path):
    """A symlink inside the folder that points outside it is not followed (Requirements 31.1-31.7)."""
    server, root = served
    try:
        os.symlink(tmp_path / "secret.txt", root / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    assert _get(server, "/link.txt")[0] == 404


def test_head_sends_no_body(served):
    """HEAD answers with headers only (Requirements 31.1-31.7)."""
    server, _ = served
    status, ctype, body = _get(server, "/index.html", "HEAD")
    assert (status, ctype, body) == (200, "text/html; charset=utf-8", b"")


def test_only_127_0_0_1_is_accepted(tmp_path):
    """The server binds 127.0.0.1 only (Requirements 31.1-31.7)."""
    root = _report(tmp_path / "report")
    with pytest.raises(cli.UsageError):
        serve.make_server(root, host="0.0.0.0", port=0)


def test_missing_report_folder_is_a_usage_error(tmp_path, capsys):
    """serve on a run without a report folder exits with USAGE (Requirements 31.1-31.7)."""
    (tmp_path / "runs" / "demo").mkdir(parents=True)
    code = cli.main(["--json", "--runs-dir", str(tmp_path / "runs"), "serve", "demo", "--port", "0"])
    envelope = json.loads(capsys.readouterr().out)
    assert code == cli.ExitCode.USAGE
    assert envelope["errors"][0]["code"] == "usage.report"


def test_missing_engine_files_warn_and_other_pages_are_served(tmp_path, monkeypatch, capsys):
    """Without vendor/relate files serve warns on stderr and in the envelope, naming the folder, and still
    serves the other pages (Requirements 30.1-30.10, 31.1-31.7)."""
    root = _report(tmp_path / "runs" / "demo" / "report", engine=False)
    assert "vendor/relate" in serve.engine_warning(root)
    answers = {}

    original = serve.ThreadingHTTPServer.serve_forever

    def fake_forever(self, poll_interval=0.5):  # noqa: ARG001
        thread = threading.Thread(target=original, args=(self, 0.05), daemon=True)
        thread.start()
        try:
            answers["index"] = _get(self, "/index.html")[0]
            answers["engine"] = _get(self, "/vendor/relate/relate.js")[0]
        finally:
            self.shutdown()
            thread.join(timeout=5)
        raise KeyboardInterrupt

    monkeypatch.setattr(serve.ThreadingHTTPServer, "serve_forever", fake_forever)
    code = cli.main(["--json", "--runs-dir", str(tmp_path / "runs"), "serve", "demo", "--port", "0"])
    captured = capsys.readouterr()
    envelope = json.loads(captured.out)
    assert code == 0
    assert answers == {"index": 200, "engine": 404}
    assert envelope["command"] == "serve" and envelope["result"]["url"].startswith("http://127.0.0.1:")
    assert envelope["result"]["engine_files_missing"] is True
    assert len(envelope["warnings"]) == 1 and "vendor/relate" in envelope["warnings"][0]
    assert "vendor/relate" in captured.err and "http://127.0.0.1:" in captured.err


def test_plain_mode_prints_the_url(tmp_path, monkeypatch, capsys):
    """Plain mode prints the URL on standard output and no warning when the engine files are there
    (Requirements 31.1-31.7)."""
    _report(tmp_path / "runs" / "demo" / "report")

    def stop(self, poll_interval=0.5):  # noqa: ARG001
        raise KeyboardInterrupt

    monkeypatch.setattr(serve.ThreadingHTTPServer, "serve_forever", stop)
    code = cli.main(["--runs-dir", str(tmp_path / "runs"), "serve", "demo", "--port", "0"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.startswith("http://127.0.0.1:")
    assert "warning" not in captured.err
