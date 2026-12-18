"""Signed-in sessions, kept on the server.

The browser holds only a random token in an httpOnly, SameSite=Strict cookie; the server keeps the token's hash, so
the session table never holds a value that would let someone sign in. A session ends after 30 minutes without use or
8 hours in all, whichever comes first. Every request that changes something must also carry the session's CSRF token
in a header, which a page on another site cannot read or send.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from ipo_note.graph.actors import Actor

COOKIE = "ipo_note_session"
CSRF_HEADER = "X-CSRF-Token"


@dataclass
class Session:
    actor: Actor
    csrf: str
    created: float
    seen: float


class Sessions:
    def __init__(self, *, idle: float = 30 * 60, absolute: float = 8 * 3600, limit: int = 500,
                 clock: Callable[[], float] = time.time) -> None:
        self.idle, self.absolute, self.limit, self.clock = idle, absolute, limit, clock
        self._by_hash: dict[str, Session] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, actor: Actor) -> tuple[str, Session]:
        token = secrets.token_urlsafe(32)
        now = self.clock()
        session = Session(actor=actor, csrf=secrets.token_urlsafe(24), created=now, seen=now)
        with self._lock:
            self._sweep(now)
            if len(self._by_hash) >= self.limit:  # the oldest goes first; nobody can fill the table for ever
                oldest = min(self._by_hash, key=lambda h: self._by_hash[h].seen)
                del self._by_hash[oldest]
            self._by_hash[self._hash(token)] = session
        return token, session

    def get(self, token: str | None) -> Session | None:
        if not token or len(token) > 200:
            return None
        now = self.clock()
        with self._lock:
            key = self._hash(token)
            session = self._by_hash.get(key)
            if session is None:
                return None
            if now - session.seen > self.idle or now - session.created > self.absolute:
                del self._by_hash[key]
                return None
            session.seen = now
            return session

    def end(self, token: str | None) -> Session | None:
        if not token:
            return None
        with self._lock:
            return self._by_hash.pop(self._hash(token), None)

    def end_all_for(self, user_id: str) -> int:
        with self._lock:
            gone = [h for h, s in self._by_hash.items() if s.actor.user_id == user_id]
            for h in gone:
                del self._by_hash[h]
            return len(gone)

    def _sweep(self, now: float) -> None:
        for key in [h for h, s in self._by_hash.items()
                    if now - s.seen > self.idle or now - s.created > self.absolute]:
            del self._by_hash[key]

    @staticmethod
    def csrf_ok(session: Session, sent: str | None) -> bool:
        return bool(sent) and hmac.compare_digest(session.csrf.encode(), (sent or "").encode())
