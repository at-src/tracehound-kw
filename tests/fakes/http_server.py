"""A local HTTP server on 127.0.0.1 for integration tests."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class LocalServer:
    """A ThreadingHTTPServer on 127.0.0.1 answering from ``route(path) -> (status, content type, body)``.

    With ``by_host=True`` the route is called as ``route(host, path)``, ``host``
    being the request's host without its port, so one server can stand in for
    several sites. The host is taken from an absolute request target (the form
    a client sends to an HTTP proxy) or else from the Host header; ``path`` is
    then the path with its query. Pointing ``HTTP_PROXY`` at ``base`` sends a
    client's requests for any http host to this server.
    """

    def __init__(self, route, *, by_host: bool = False) -> None:  # noqa: ANN001
        self.route = route
        self.log: list[tuple[str, str]] = []   # (request target, user agent)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                server.log.append((self.path, self.headers.get("User-Agent", "")))
                if by_host:
                    host, path = _host_and_path(self.path, self.headers.get("Host") or "")
                    status, ctype, body = server.route(host, path)
                else:
                    status, ctype, body = server.route(self.path)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: ANN002
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> LocalServer:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        self.httpd.shutdown()
        self.httpd.server_close()


def _host_and_path(target: str, host_header: str) -> tuple[str, str]:
    """The lowercased host without port, and the path with query, of a request target."""
    if target.startswith(("http://", "https://")):
        parts = urlsplit(target)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        return (parts.hostname or "").lower(), path
    return host_header.rsplit(":", 1)[0].lower(), target
