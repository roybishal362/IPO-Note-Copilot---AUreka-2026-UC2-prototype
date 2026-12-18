"""Who may sign in, and with which roles.

The directory is a YAML file the bank controls: `profiles/demo/users.yaml` holds the synthetic demo personas, and the
bank's own list lives in the private root (`bank/users.yaml`), never in the repository. In the bank profile every user
must have a password hash; in the demo a persona without one signs in by name, which the sign-in screen says plainly.
In a deployment the bank's single sign-on would replace this file; the roles and the checks behind them stay the same.

Passwords are never stored: only PBKDF2-SHA256 hashes, written by `ipo-note users add`, which asks for the password
itself so it never passes through a file, a log or a chat.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, ValidationError

from ipo_note.graph.actors import Actor, Role
from ipo_note.records import Frozen

ITERATIONS = 600_000  # OWASP's 2023 figure for PBKDF2-HMAC-SHA256
_SCHEME = "pbkdf2_sha256"


class DirectoryError(ValueError):
    """The users file is missing, malformed or unsafe for the profile."""


class SignInRefused(PermissionError):
    """Said the same way whatever the reason, so a refusal does not tell anyone which user ids exist."""


def hash_password(password: str, *, iterations: int = ITERATIONS, salt: bytes | None = None) -> str:
    if len(password) < 12:
        raise ValueError("a password needs at least 12 characters")
    salt = salt or secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{_SCHEME}${iterations}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, rounds, salt, key = encoded.split("$")
        iterations = int(rounds)
        if scheme != _SCHEME or not 100_000 <= iterations <= 5_000_000:
            return False
        expected = base64.b64decode(key + "=" * (-len(key) % 4), altchars=b"-_")
        got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                  base64.b64decode(salt + "=" * (-len(salt) % 4), altchars=b"-_"), iterations)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw, altchars=b"-_").decode("ascii").rstrip("=")


_DUMMY = hash_password("a password nobody has, for timing", iterations=ITERATIONS, salt=b"\0" * 16)


class UserRecord(Frozen):
    user_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    name: str = Field(min_length=1, max_length=120)
    roles: tuple[Role, ...] = Field(min_length=1)
    password: str | None = Field(default=None, repr=False, pattern=r"^pbkdf2_sha256\$\d+\$[A-Za-z0-9_-]+\$[A-Za-z0-9_-]+$")
    disabled: bool = False

    def actor(self) -> Actor:
        return Actor(user_id=self.user_id, name=self.name, roles=self.roles)


class Throttle:
    """After `limit` refused sign-ins for one user id within `window` seconds, that id waits out the window."""

    def __init__(self, limit: int = 5, window: float = 900.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.window, self.clock = limit, window, clock
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> list[float]:
        now = self.clock()
        kept = [t for t in self._fails.get(key, []) if now - t < self.window]
        self._fails[key] = kept
        return kept

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key)) >= self.limit

    def fail(self, key: str) -> None:
        with self._lock:
            self._recent(key).append(self.clock())

    def clear(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


class Directory:
    def __init__(self, users: list[UserRecord], *, passwords_required: bool, throttle: Throttle | None = None) -> None:
        ids = [u.user_id for u in users]
        if len(ids) != len(set(ids)):
            raise DirectoryError("a user id appears twice in the users file")
        if passwords_required and any(u.password is None for u in users if not u.disabled):
            missing = ", ".join(u.user_id for u in users if u.password is None and not u.disabled)
            raise DirectoryError(f"every user needs a password in this profile; none is set for {missing}. "
                                 "Set one with: ipo-note users add <user id>")
        self._users = {u.user_id: u for u in users}
        self.passwords_required = passwords_required
        self.throttle = throttle or Throttle()

    @classmethod
    def load(cls, path: Path, *, passwords_required: bool, throttle: Throttle | None = None) -> Directory:
        if not path.is_file():
            raise DirectoryError(f"No users file at {path}. Create it with: ipo-note users add <user id>")
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            users = [UserRecord.model_validate(u) for u in raw.get("users") or []]
        except (yaml.YAMLError, ValidationError, AttributeError) as exc:
            raise DirectoryError(f"The users file {path.name} is not valid: {exc}") from None
        return cls(users, passwords_required=passwords_required, throttle=throttle)

    def personas(self) -> list[dict[str, Any]]:
        """The people the demo sign-in screen offers. Empty where passwords are required: nobody is listed there."""
        if self.passwords_required:
            return []
        return [{"user_id": u.user_id, "name": u.name, "roles": [r.value for r in u.roles],
                 "needs_password": u.password is not None} for u in self._users.values() if not u.disabled]

    def get(self, user_id: str) -> Actor | None:
        user = self._users.get(user_id)
        return None if user is None or user.disabled else user.actor()

    def authenticate(self, user_id: str, password: str | None) -> Actor:
        key = user_id.strip().lower()[:64]
        if self.throttle.blocked(key):
            raise SignInRefused("Too many attempts for this user. Wait 15 minutes and try again.")
        user = self._users.get(key)
        stored = user.password if user is not None else None
        if stored is None and not self.passwords_required and user is not None and not user.disabled:
            return user.actor()  # a demo persona with no password
        ok = verify_password(password or "", stored or _DUMMY)  # the same work whether or not the user exists
        if user is None or user.disabled or stored is None or not ok:
            self.throttle.fail(key)
            raise SignInRefused("That user id and password do not match.")
        self.throttle.clear(key)
        return user.actor()


def add_user(path: Path, user_id: str, name: str, roles: list[str], password: str) -> None:
    """Add or replace one user in the file, with a fresh hash. The rest of the file is kept as it is."""
    record = UserRecord(user_id=user_id, name=name, roles=tuple(Role(r) for r in roles),
                        password=hash_password(password))
    raw: dict[str, Any] = {"users": []}
    if path.is_file():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {"users": []}
    users = [u for u in raw.get("users") or [] if u.get("user_id") != user_id]
    users.append(record.model_dump(mode="json", exclude_none=True, exclude_defaults=True) | {"roles": list(roles)})
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump({"users": users}, sort_keys=False, allow_unicode=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)
