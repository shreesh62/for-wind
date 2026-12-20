"""Local fixture sites for sign-in testing (VM only, never production).

A tiny stdlib HTTP server that mimics the sign-in surfaces JARVIS must
handle like a human: username/password form, Google one-click, account
chooser, 2FA, CAPTCHA, wrong password, session expiry, already
signed-in, logout, and a phishing lookalike page. Passwords are random
per server instance and only exposed to the in-process test harness;
they are never printed, logged or written to disk.
"""

from __future__ import annotations

import html
import secrets
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict
from urllib.parse import parse_qs, urlparse


def _page(title: str, body: str) -> bytes:
    return (f"<!doctype html><html><head><title>{title}</title></head>"
            f"<body><h1>{title}</h1>{body}</body></html>").encode()


def _form(action: str, error: str = "", banner: str = "",
          username_label: str = "Username") -> bytes:
    return _page("Sign in", f"""
      {f'<p role="alert">{error}</p>' if error else ''}
      {f'<p>{banner}</p>' if banner else ''}
      <form method="post" action="{action}">
        <label>{username_label}
          <input id="username" name="username" type="text"
                 placeholder="{username_label}"></label>
        <label>Password
          <input id="password" name="password" type="password"
                 placeholder="Password"></label>
        <button id="submit" type="submit">Log in</button>
      </form>""")


class FixtureSite:
    """Start/stop a fixture origin on 127.0.0.1 with a random port."""

    def __init__(self) -> None:
        self.passwords: Dict[str, str] = {
            "alice@example.com": secrets.token_urlsafe(18),
            "bob@example.com": secrets.token_urlsafe(18),
            "shreesh.fixture": secrets.token_urlsafe(18),
        }
        self.sessions: Dict[str, str] = {}
        self.login_posts = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # never log credentials
                pass

            def _send(self, body: bytes, status: int = 200,
                      cookie: str = "") -> None:
                self.send_response(status)
                self.send_header("Content-Type", "text/html")
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _user(self) -> str:
                cookie = SimpleCookie(self.headers.get("Cookie", ""))
                morsel = cookie.get("session")
                return outer.sessions.get(morsel.value, "") \
                    if morsel else ""

            def _home(self, user: str) -> bytes:
                return _page("Home", f"""
                  <p>Welcome {html.escape(user)}</p><p>Inbox Compose Search mail</p>
                  <nav>Home Search Explore Messages Profile</nav>
                  <form method="post" action="/logout">
                    <button id="logout" type="submit">Sign out</button>
                  </form>""")

            def do_GET(self):  # noqa: N802
                path = urlparse(self.path).path
                query = parse_qs(urlparse(self.path).query)
                mode = (query.get("mode") or [""])[0]
                user = self._user()
                if path in ("/", "/home"):
                    if user:
                        return self._send(self._home(user))
                    return self._send(_form("/login"))
                if path == "/login":
                    if user and mode != "expired":
                        return self._send(self._home(user))
                    if mode == "expired":
                        return self._send(_form(
                            "/login",
                            banner="Your session expired. "
                                   "Please sign in again."))
                    if mode == "twofactor":
                        return self._send(_page("Verify", """
                          <p>2-Step Verification</p>
                          <p>Enter the verification code from your
                             authenticator app.</p>
                          <input id="code" placeholder="Enter code">
                          <button id="verify">Verify</button>"""))
                    if mode == "captcha":
                        return self._send(_page("Security check", """
                          <p>Verify you are human</p>
                          <label><input type="checkbox" id="robot">
                            I'm not a robot</label>
                          <p>reCAPTCHA</p>"""))
                    if mode == "google":
                        return self._send(_page("Sign in", """
                          <form method="post" action="/google-oneclick">
                            <button id="google" type="submit">
                              Continue as alice@example.com</button>
                          </form>
                          <p>or</p>
                          <button id="with-google">Sign in with Google
                          </button>"""))
                    if mode == "chooser":
                        return self._send(_page("Choose an account", """
                          <p>Choose an account to continue</p>
                          <form method="post" action="/choose">
                            <button name="account"
                              value="alice@example.com">
                              alice@example.com</button>
                            <button name="account"
                              value="bob@example.com">
                              bob@example.com</button>
                          </form>
                          <a href="/login">Use another account</a>"""))
                    if mode == "username-first":
                        return self._send(_page("Sign in", """
                          <form method="post" action="/username-step">
                            <label>Email
                              <input id="username" name="username"
                                type="email" placeholder="Email"></label>
                            <button id="next" type="submit">Next
                            </button></form>"""))
                    return self._send(_form("/login"))
                if path == "/instagram":
                    if user:
                        return self._send(self._home(user))
                    return self._send(_form(
                        "/login", username_label="Phone, username, or email"))
                if path == "/phish":
                    # Lookalike content on a non-service origin; the
                    # executor must refuse before typing anything.
                    return self._send(_page("Instagram Login", """
                      <p>Log in to Instagram</p>
                      <form method="post" action="/login">
                        <input id="username" placeholder="Username">
                        <input id="password" type="password"
                               placeholder="Password">
                        <button id="submit" type="submit">Log in
                        </button></form>"""))
                if path == "/mail":
                    if user:
                        return self._send(_page("Mail", f"""
                          <p>Inbox</p><button>Compose</button>
                          <input placeholder="Search mail">
                          <p>{html.escape(user)}</p>
                          <form method="post" action="/logout">
                            <button id="logout" type="submit">
                              Sign out</button></form>"""))
                    return self._send(_form(
                        "/login", username_label="Email"))
                return self._send(_page("Not found", "<p>404</p>"), 404)

            def do_POST(self):  # noqa: N802
                path = urlparse(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                form = parse_qs(self.rfile.read(length).decode())
                get = lambda k: (form.get(k) or [""])[0]  # noqa: E731
                if path == "/login":
                    outer.login_posts += 1
                    user, pw = get("username"), get("password")
                    if outer.passwords.get(user) == pw and pw:
                        token = secrets.token_urlsafe(16)
                        outer.sessions[token] = user
                        return self._send(
                            self._home(user),
                            cookie=f"session={token}; Path=/; HttpOnly")
                    return self._send(_form(
                        "/login",
                        error="Wrong password. Try again or click "
                              "Forgot password."))
                if path == "/username-step":
                    user = get("username")
                    return self._send(_page("Welcome", f"""
                      <p>{html.escape(user)}</p>
                      <form method="post" action="/login">
                        <input id="username" name="username"
                               type="hidden" value="{html.escape(user, quote=True)}">
                        <label>Password
                          <input id="password" name="password"
                            type="password" placeholder="Password">
                        </label>
                        <button id="submit" type="submit">Sign in
                        </button></form>"""))
                if path in ("/google-oneclick", "/choose"):
                    user = get("account") or "alice@example.com"
                    token = secrets.token_urlsafe(16)
                    outer.sessions[token] = user
                    return self._send(
                        self._home(user),
                        cookie=f"session={token}; Path=/; HttpOnly")
                if path == "/logout":
                    cookie = SimpleCookie(
                        self.headers.get("Cookie", ""))
                    morsel = cookie.get("session")
                    if morsel:
                        outer.sessions.pop(morsel.value, None)
                    return self._send(
                        _form("/login"),
                        cookie="session=; Path=/; Max-Age=0")
                return self._send(_page("Not found", "<p>404</p>"), 404)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True)

    def url(self, path: str) -> str:
        return self.origin + path

    def start(self) -> "FixtureSite":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> "FixtureSite":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
