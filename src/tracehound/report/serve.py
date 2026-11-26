"""``tracehound serve``: serve a run's report folder over local HTTP (Requirements 31.1, 31.6, 31.7).

The explorer needs HTTP: its worker loads Relate's WebAssembly build and
fetches ``graph.json``, which browsers refuse from ``file://``. The server

- listens on 127.0.0.1 only;
- serves files from the report folder only: a path with ``..``, a drive or
  scheme part, a backslash or a NUL byte is refused, and a path whose real
  location (after symlinks) is outside the folder is refused;
- lists no folder (a folder path gives 404; ``/`` gives ``index.html``);
- sends ``application/wasm`` for ``.wasm`` and fixed types for HTML, CSS,
  JavaScript and JSON, whatever the system's type table says;
- needs no network beyond the local socket.

A report folder without the Relate engine files in ``vendor/relate/`` is
still served, with a warning naming the folder; only the explorer needs them.
"""

from __future__ import annotations

import argparse
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError
from tracehound.report.wasm import VENDOR_PATH, missing_engine_files

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
REPORT_DIR = "report"
INDEX = "index.html"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".cypher": "text/plain; charset=utf-8",
}
DEFAULT_TYPE = "application/octet-stream"


def content_type(path: Path) -> str:
    """The Content-Type sent for ``path``."""
    return CONTENT_TYPES.get(path.suffix.lower(), DEFAULT_TYPE)


def resolve_request(root: Path, raw_path: str) -> Path | None:
    """The file under ``root`` that request path ``raw_path`` names, or ``None`` when it is refused or missing."""
    path = unquote(urlsplit(raw_path).path)
    if "\x00" in path or "\\" in path:
        return None
    segments = [s for s in path.split("/") if s]
    if any(s in (".", "..") or ":" in s for s in segments):
        return None
    if not segments:
        segments = [INDEX]
    base = root.resolve()
    try:
        target = base.joinpath(*segments).resolve()
    except (OSError, ValueError):
        return None
    if target != base and not target.is_relative_to(base):
        return None
    return target if target.is_file() else None


def make_handler(root: Path) -> type[BaseHTTPRequestHandler]:
    """A request handler class serving files from ``root`` only."""
    root = Path(root)

    class ReportHandler(BaseHTTPRequestHandler):
        server_version = "tracehound"
        sys_version = ""

        def _send(self, body: bool) -> None:
            target = resolve_request(root, self.path)
            if target is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            try:
                data = target.read_bytes()
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type(target))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if body:
                self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._send(True)

        def do_HEAD(self) -> None:  # noqa: N802
            self._send(False)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    return ReportHandler


def make_server(root: Path, *, host: str = HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """A server bound to ``host`` (127.0.0.1 only) and ``port`` (0 picks a free one) serving ``root``."""
    if host != HOST:
        raise UsageError(f"serve listens on {HOST} only, not {host!r}", code="usage.arguments", field="host")
    root = Path(root)
    if not root.is_dir():
        raise UsageError(f"report folder {root.as_posix()} does not exist; run export and build first",
                         code="usage.report", field="run")
    try:
        server = ThreadingHTTPServer((host, port), make_handler(root))
    except OSError as exc:
        raise UsageError(f"cannot listen on {host}:{port}: {exc}", code="usage.arguments", field="port") from None
    server.daemon_threads = True
    return server


def engine_warning(root: Path) -> str | None:
    """The warning for a report folder without the Relate engine files, or ``None`` when they are there."""
    folder = Path(root) / VENDOR_PATH
    missing = missing_engine_files(folder)
    if not missing:
        return None
    return (f"the Relate engine files are missing from {folder.as_posix()} ({', '.join(missing)}); "
            "the explorer cannot run, the other report pages are served")


def server_url(server: ThreadingHTTPServer) -> str:
    host, port = server.server_address[:2]
    return f"http://{host}:{port}/"


def _serve_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound serve <run> [--port N] [--host 127.0.0.1]``: serve ``runs/<run>/report`` until stopped."""
    from tracehound.runs import check_run_name  # noqa: PLC0415

    root = Path(ctx.runs_dir) / check_run_name(args.run) / REPORT_DIR
    server = make_server(root, host=args.host, port=args.port)
    url = server_url(server)
    warning = engine_warning(root)
    if warning:
        sys.stderr.write(f"tracehound: warning: {warning}\n")
    sys.stderr.write(f"tracehound: serving {root.as_posix()} at {url} (explorer: {url}explorer.html); "
                     "press Ctrl+C to stop\n")
    if not ctx.json:
        sys.stdout.write(url + "\n")
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    result = {"url": url, "folder": root.as_posix(), "explorer": f"{url}explorer.html",
              "engine_files_missing": warning is not None}
    return CommandResult(result=result, run=args.run, warnings=[warning] if (warning and ctx.json) else [],
                         text="")


def _configure_serve(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, metavar="N",
                        help=f"port to listen on (default {DEFAULT_PORT}; 0 picks a free one)")
    parser.add_argument("--host", default=HOST, choices=[HOST], help=f"address to listen on ({HOST} only)")


register(Command(name="serve", help="serve the run's report folder on 127.0.0.1, for the explorer",
                 configure=_configure_serve, handler=_serve_handler))


__all__ = ["CONTENT_TYPES", "HOST", "content_type", "engine_warning", "make_handler", "make_server",
           "resolve_request", "server_url"]
