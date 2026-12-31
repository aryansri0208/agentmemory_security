"""Read-only JSON API on this computer only, for the frontend.

Any website you visit can make your browser send requests to 127.0.0.1. So every
request must name this server as its host, and must not come from another site.

Other accounts and programs on this computer can connect too. So every /api/
request must also carry a token that is made fresh each time the server starts.
"""
import hmac
import json
import mimetypes
import os
import secrets
import socketserver
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import query, store

HOST = "127.0.0.1"
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    # The page may load only its own files and call only this API.
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:;"
                               " object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
}


class Problem(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    server_version, sys_version = "security_graph", ""

    def do_GET(self):
        try:
            url = urlsplit(self.path)
            self._check_caller(is_api=url.path.startswith("/api/"))
            if url.path.startswith("/api/"):
                self._check_token()
                kind, body = "application/json", json.dumps(self._api(url)).encode()
            else:
                kind, body = self._file(url.path)
            self._send(200, kind, body)
        except Problem as p:
            self._send(p.code, "application/json", json.dumps({"error": p.message}).encode())
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            self._send(500, "application/json", b'{"error": "could not read the graph"}')

    def _refuse(self):
        self._send(405, "application/json", b'{"error": "read-only"}')

    do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _refuse

    def _check_caller(self, is_api):
        port = self.server.server_address[1]
        names = [f"{HOST}:{port}", f"localhost:{port}"]
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].lower() not in names:
            raise Problem(403, "unexpected host")
        for origin in self.headers.get_all("Origin") or []:
            if origin.lower() != "http://" + hosts[0].lower():
                raise Problem(403, "unexpected origin")
        # Images and scripts on other sites send no Origin, but browsers do send this.
        # Following a link to the page is fine: its files hold no memory data.
        opening_page = (not is_api and self.headers.get("Sec-Fetch-Mode") == "navigate"
                        and self.headers.get("Sec-Fetch-Dest") == "document")
        if self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none") and not opening_page:
            raise Problem(403, "unexpected origin")

    def _check_token(self):
        given = self.headers.get_all("X-Token") or []
        if len(given) != 1 or not hmac.compare_digest(given[0].encode("latin-1", "replace"),
                                                      self.server.token.encode()):
            raise Problem(401, "token required")
        self.server.last_used = time.monotonic()

    def _api(self, url):
        given = {k: v[-1] for k, v in parse_qs(url.query).items()}
        name = url.path.removeprefix("/api/")
        if name not in ("graph", "trace", "status"):
            raise Problem(404, "no such endpoint")
        if name == "trace" and not given.get("node"):
            raise Problem(400, "node is required")
        try:
            conn = store.connect_read_only(self.server.db)
        except FileNotFoundError:
            raise Problem(503, "no graph yet") from None
        try:
            if name == "graph":
                return query.load_graph(conn, given.get("project"))
            if name == "status":
                return query.status(conn)
            return query.trace(conn, given["node"])
        except KeyError:
            raise Problem(404, "no such node") from None
        finally:
            conn.close()

    def _file(self, path):
        """A file from the frontend folder. Never anything outside it, hidden, or percent-encoded."""
        root = self.server.static
        parts = [p for p in path.split("/") if p] or ["index.html"]
        kind = mimetypes.guess_type(parts[-1])[0]
        if root and kind and not any(p.startswith(".") or "%" in p or "\\" in p for p in parts):
            target = root.joinpath(*parts).resolve()
            if target.is_relative_to(root) and target.is_file():
                return kind, target.read_bytes()
        raise Problem(404, "not found")

    def _send(self, code, kind, body):
        self.send_response(code)
        if kind.startswith("text/") or kind.endswith(("json", "javascript")):
            kind += "; charset=utf-8"
        for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": len(body)}.items():
            self.send_header(name, str(value))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, db, port=0, static=None):
        self.db = os.fspath(db)
        self.static = Path(static).resolve() if static else None
        self.token = secrets.token_urlsafe(32)  # kept in memory only
        self.last_used = time.monotonic()  # last request with the token, so an unused server can stop
        super().__init__((HOST, port), Handler)

    @property
    def url(self):
        """The link to open. Browsers never send the part after # to a server."""
        return f"http://{HOST}:{self.server_port}/#token={self.token}"

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)  # skips a name lookup, which could use the network
        self.server_name, self.server_port = self.server_address[:2]
