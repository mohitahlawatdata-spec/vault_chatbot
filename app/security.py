"""Signed tokens and simple rate limits."""

import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque

LOGIN_LINK_SECONDS = 10 * 60
SESSION_SECONDS = 12 * 60 * 60


def sign(key: bytes, message: str) -> str:
    digest = hmac.new(key, message.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def signature_ok(key: bytes, message: str, signature: str) -> bool:
    return hmac.compare_digest(sign(key, message).encode(), signature.encode())


class OrderTokens:
    """Proves that a browser belongs to the person who made an order."""

    def __init__(self, key: bytes):
        self._key = key

    def make(self, order_id: str) -> str:
        return sign(self._key, order_id)

    def ok(self, order_id: str, token: str) -> bool:
        return signature_ok(self._key, order_id, token)


class AdminAuth:
    """Admin login without a password: the bot sends the owner a link that works once."""

    def __init__(self, session_key: bytes):
        self._session_key = session_key
        self._login_links: dict[str, float] = {}  # token -> time it stops working

    def new_login_token(self) -> str:
        now = time.time()
        self._login_links = {
            token: until for token, until in self._login_links.items() if until > now
        }
        token = secrets.token_urlsafe(32)
        self._login_links[token] = now + LOGIN_LINK_SECONDS
        return token

    def use_login_token(self, token: str) -> str | None:
        """Returns a new session, or None if the link is wrong, old or already used."""
        if self._login_links.pop(token, 0) < time.time():
            return None
        body = f"{int(time.time()) + SESSION_SECONDS}.{secrets.token_urlsafe(16)}"
        return f"{body}.{sign(self._session_key, body)}"

    def session_ok(self, session: str) -> bool:
        body, _, signature = session.rpartition(".")
        if not body or not signature_ok(self._session_key, body, signature):
            return False
        return int(body.partition(".")[0]) > time.time()

    def form_token(self, session: str) -> str:
        """Goes into every admin form, so other websites cannot submit them."""
        return sign(self._session_key, "form:" + session)

    def form_ok(self, session: str, token: str) -> bool:
        return signature_ok(self._session_key, "form:" + session, token)


class RateLimit:
    def __init__(self, count: int, seconds: int):
        self._count = count
        self._seconds = seconds
        self._hits: defaultdict[str, deque[float]] = defaultdict(deque)

    def allow(self, who: str) -> bool:
        now = time.monotonic()
        if len(self._hits) > 10_000:
            self._hits.clear()
        hits = self._hits[who]
        while hits and hits[0] <= now - self._seconds:
            hits.popleft()
        if len(hits) >= self._count:
            return False
        hits.append(now)
        return True
