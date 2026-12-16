"""A tiny local web server for crawler tests, so no test touches the real internet."""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class Site:
    """routes: path -> (status, body) or (status, body, content_type), or a callable
    taking the 1-based request count for that path and returning one of those."""

    def __init__(self):
        self.routes = {}
        self.requests = []  # (time, path, user_agent)
        self.counts = {}
        self._server = None

    @property
    def base(self):
        return f"http://127.0.0.1:{self._server.server_port}"

    def paths(self):
        return [p for _, p, _ in self.requests]

    def start(self):
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                site.counts[path] = site.counts.get(path, 0) + 1
                site.requests.append((time.monotonic(), path, self.headers.get("User-Agent", "")))
                route = site.routes.get(path, (404, "not found"))
                if callable(route):
                    route = route(site.counts[path])
                status, body, *rest = route
                ctype = rest[0] if rest else "text/html; charset=utf-8"
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self):
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def site():
    s = Site()
    s.start()
    yield s
    s.stop()
