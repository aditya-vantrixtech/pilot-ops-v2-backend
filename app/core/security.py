import re
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi.concurrency import run_in_threadpool

from app.core.config import get_settings

_hasher = PasswordHasher()  # argon2id
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
_ALGO = "HS256"


def _hash(pw: str) -> str:
    return _hasher.hash(pw)


def _verify(hash_: str, pw: str) -> bool:
    try:
        return _hasher.verify(hash_, pw)
    except (VerificationError, InvalidHashError):
        return False


async def hash_password(pw: str) -> str:
    return await run_in_threadpool(_hash, pw)


async def verify_password(hash_: str | None, pw: str) -> bool:
    """Constant-ish time: an unknown user (hash_ None) still burns a hash verification."""
    return await run_in_threadpool(_verify, hash_ or _DUMMY_HASH, pw) and hash_ is not None


def create_access_token(user_id: str) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=s.jwt_expire_minutes)
    token = jwt.encode(
        {"sub": user_id, "iat": int(now.timestamp()), "exp": exp}, s.jwt_secret, algorithm=_ALGO
    )
    return token, s.jwt_expire_minutes * 60


def decode_access_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(
            token, get_settings().jwt_secret, algorithms=[_ALGO], options={"require": ["sub", "exp"]}
        )
    except jwt.PyJWTError:
        return None


_USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,50}$")


def valid_username(u: str) -> bool:
    return bool(_USERNAME_RE.match(u))


class LoginThrottle:
    """In-process failed-login lockout keyed by username (known or not, so it leaks nothing).

    Per-process state: with several workers the effective limit is multiplied by the worker count.
    """

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        window = get_settings().login_lockout_minutes * 60
        recent = [t for t in self._fails.get(key, []) if now - t < window]
        if recent:
            self._fails[key] = recent
        else:
            self._fails.pop(key, None)
        return recent

    def retry_after(self, key: str) -> int:
        """Seconds until unlocked (0 if not locked)."""
        s = get_settings()
        now = time.monotonic()
        with self._lock:
            recent = self._recent(key, now)
            if len(recent) >= s.login_max_failures:
                return max(1, int(recent[0] + s.login_lockout_minutes * 60 - now))
        return 0

    def failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._recent(key, now)
            self._fails.setdefault(key, []).append(now)

    def success(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()


login_throttle = LoginThrottle()
