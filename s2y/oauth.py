"""Minimal OAuth 2.0 Authorization Code + PKCE helper with a loopback redirect.

Used for Spotify (PKCE, no client secret needed) and for the official Google
"Desktop app" OAuth client (YouTube Data API backend). The browser opens the
provider's own login page - this program never sees your password.
"""

from __future__ import annotations

import base64
import hashlib
import html
import http.server
import secrets
import threading
import time
import urllib.parse
import webbrowser

import requests

from .i18n import _, tr


class OAuthError(RuntimeError):
    pass


def make_pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


_SUCCESS_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>OK</title></head>
<body style="font-family:Segoe UI,sans-serif;background:#111;color:#eee;display:flex;align-items:center;
justify-content:center;height:100vh"><div><h2>{msg}</h2><p>{hint}</p></div></body></html>"""


def run_loopback_flow(
    auth_url_base: str, params: dict, port: int, path: str = "/callback", timeout_s: int = 300
) -> str:
    """Open browser at the auth URL, wait for redirect on 127.0.0.1:<port><path>, return the code."""
    state = secrets.token_urlsafe(24)
    params = dict(params, state=state)
    result: dict = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != path:
                self.send_response(404)
                self.end_headers()
                return
            q = urllib.parse.parse_qs(parsed.query)
            if q.get("state", [None])[0] != state:
                result["error"] = "state mismatch (possible CSRF) - try again"
            elif "error" in q:
                result["error"] = q["error"][0]
            else:
                result["code"] = q.get("code", [None])[0]
            ok = "code" in result and result["code"]
            msg = _("Połączono ✔") if ok else tr("Błąd: {msg}", msg=result.get("error"))
            body = _SUCCESS_HTML.format(msg=html.escape(msg), hint=_("Możesz zamknąć tę kartę i wrócić do programu."))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            done.set()

        def log_message(self, format, *args):  # noqa: A002 - silence
            pass

    try:
        server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        raise OAuthError(tr("Port {port} jest zajęty ({msg})", port=port, msg=exc)) from exc
    server.timeout = 1
    url = auth_url_base + "?" + urllib.parse.urlencode(params)
    webbrowser.open(url)
    deadline = time.time() + timeout_s
    try:
        while not done.is_set() and time.time() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not done.is_set():
        raise OAuthError(_("Minął czas na logowanie (5 min). Spróbuj ponownie."))
    if not result.get("code"):
        raise OAuthError(tr("Logowanie odrzucone: {msg}", msg=result.get("error")))
    return result["code"]


def token_request(token_url: str, data: dict) -> dict:
    resp = requests.post(token_url, data=data, timeout=30)
    if resp.status_code != 200:
        raise OAuthError(f"Token endpoint {resp.status_code}: {resp.text[:300]}")
    tok = resp.json()
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    return tok
