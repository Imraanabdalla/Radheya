"""
Who may use the web version.

There is one user and one secret token. A browser gets a signed cookie for it, scripts send
"Authorization: Bearer <token>". Without a token the server only answers this PC itself.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

COOKIE = "radheya_session"
SESSION_SECONDS = 30 * 86400
MIN_TOKEN = 12                              # characters, for anything that is reachable from outside
MAX_FAILURES, FAILURE_WINDOW = 10, 600      # wrong tokens per client, seconds


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def stored_token(folder: Path) -> tuple[str, bool]:
    """The generated token, and whether it is new. It stays the same after a restart."""
    path = folder / "web_token.txt"
    try:
        token = path.read_text(encoding="utf-8").strip()
        if len(token) >= MIN_TOKEN:
            return token, False
    except OSError:
        pass
    token = secrets.token_urlsafe(24)
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return token, True


class Auth:
    def __init__(self, token: str = "", allowed_origins: tuple[str, ...] = ()):
        self.token = token                  # "" = nobody has to sign in
        self.allowed_origins = {o.lower() for o in allowed_origins}
        self._local_hosts = {"localhost", "127.0.0.1", "::1"} | {urlsplit(o).hostname for o in self.allowed_origins}
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    @property
    def required(self) -> bool:
        return bool(self.token)

    # ------------------------------------------------------------- session
    def _sign(self, expires: str) -> bytes:
        return hmac.new(self.token.encode(), f"session:{expires}".encode(), hashlib.sha256).hexdigest().encode()

    def new_session(self) -> str:
        expires = str(int(time.time()) + SESSION_SECONDS)
        return f"{expires}.{self._sign(expires).decode()}"

    def valid_session(self, cookie: str) -> bool:
        expires, _, signature = cookie.partition(".")
        if not (self.token and expires.isascii() and expires.isdigit() and len(expires) < 12):
            return False
        return hmac.compare_digest(signature.encode(), self._sign(expires)) and int(expires) > time.time()

    # --------------------------------------------------------------- token
    @staticmethod
    def _client(address: str) -> str:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return address
        # One IPv6 user has a whole /64 network of addresses.
        return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)

    def seconds_to_wait(self, address: str) -> int:
        """How long this client is locked out after too many wrong tokens; 0 = not at all."""
        now = time.time()
        with self._lock:
            recent = [t for t in self._failures.get(self._client(address), ()) if t > now - FAILURE_WINDOW]
        return int(recent[-MAX_FAILURES] + FAILURE_WINDOW - now) + 1 if len(recent) >= MAX_FAILURES else 0

    def valid_token(self, given: str, address: str) -> bool:
        if self.token and hmac.compare_digest(given.encode(), self.token.encode()):
            return True
        now = time.time()
        with self._lock:
            if len(self._failures) > 5000:              # a flood must not fill the memory
                self._failures = {c: t for c, t in self._failures.items() if t[-1] > now - FAILURE_WINDOW}
            self._failures.setdefault(self._client(address), []).append(now)
            del self._failures[self._client(address)][:-MAX_FAILURES]
        return False

    # ------------------------------------------------- other sites' requests
    def origin_ok(self, method: str, headers) -> bool:
        """Changes may only come from our own page: any website can make a browser send a POST to this server."""
        if method in ("GET", "HEAD", "OPTIONS"):
            return True
        origin = headers.get("origin")
        if origin is None:                              # not a browser, or an old one
            return headers.get("sec-fetch-site", "none") in ("none", "same-origin")
        return origin.lower() in self.allowed_origins or \
            urlsplit(origin).netloc.lower() == headers.get("host", "").lower() != ""

    def host_ok(self, headers) -> bool:
        """Without sign-in, only names of this PC count. (Else a website could rebind its own name to 127.0.0.1.)"""
        try:
            return urlsplit("//" + headers.get("host", "")).hostname in self._local_hosts
        except ValueError:
            return False
