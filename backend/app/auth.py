"""Login tokens.

Passwords never reach Python's comparison logic: Postgres checks them
(app.authenticate, bcrypt via pgcrypto). After a successful login the API
hands out a signed token (JWT) that carries only the user id and an expiry.
The browser sends it back as  Authorization: Bearer <token>.

Rule 6 (mongodb-design.md): the user id ALWAYS comes from
this token, never from a request body, so nobody can act as another user by
editing a JSON field.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.db import postgres

_bearer = HTTPBearer(auto_error=False)


def create_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user_id), "iat": now, "exp": now + timedelta(hours=settings.token_hours)},
                      settings.jwt_secret, algorithm="HS256")


def _decode(creds: HTTPAuthorizationCredentials | None) -> int | None:
    if creds is None:
        return None
    try:
        return int(jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid or expired token") from None


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> int:
    """For endpoints that need a logged-in user.

    A valid signature only proves WE issued the token, not that the account still
    exists: after DELETE /api/me the old token stays valid until it expires. So
    every protected request also checks the account in Postgres (_account_exists)
    and refuses a deleted account with 401
    before the endpoint runs - otherwise it could still write, e.g. MongoDB reviews,
    which Postgres foreign keys cannot guard."""
    user_id = _decode(creds)
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="log in first")
    if not _account_exists(user_id):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="account no longer exists")
    return user_id


def optional_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> int | None:
    """For public endpoints that behave slightly differently when logged in (e.g. search logging).
    A token that has expired (after token_hours), is not ours, or belongs to a deleted account is
    treated as a visitor: a stale token left in the browser must not break the public search page,
    and a deleted account's id must not be written into the search log. Endpoints that need the
    user still refuse it (current_user)."""
    try:
        user_id = _decode(creds)
    except HTTPException:
        return None
    if user_id is None or not _account_exists(user_id):
        return None
    return user_id


@contextmanager
def account_locked(user_id: int) -> Iterator[None]:
    """Keep the account from being deleted while a MongoDB write runs inside this block.

    Postgres writes need no such guard: their foreign keys to app.app_user lock the
    account row. MongoDB writes have nothing pointing back to Postgres, so a deletion
    landing between current_user's check and the write would leave the write behind.
    FOR KEY SHARE holds the row until the block ends; DELETE /api/me takes FOR UPDATE
    on the same row first, so the two wait for each other instead of overlapping:
    a write already running finishes and is then cleaned up by the deletion, and a
    write arriving during a deletion waits, finds the account gone and gets 401.
    The lock blocks only deletion, not other writers or a rename."""
    with postgres.as_user(user_id) as conn:
        row = conn.execute("SELECT 1 FROM app.app_user WHERE user_id = %s FOR KEY SHARE", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="account no longer exists")
        yield


def _account_exists(user_id: int) -> bool:
    """One primary-key lookup; row-level security limits it to the user's own row."""
    with postgres.as_user(user_id) as conn:
        return conn.execute("SELECT 1 FROM app.app_user WHERE user_id = %s", (user_id,)).fetchone() is not None
