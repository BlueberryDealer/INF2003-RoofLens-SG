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

from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings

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
    """For endpoints that need a logged-in user."""
    user_id = _decode(creds)
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="log in first")
    return user_id


def optional_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> int | None:
    """For public endpoints that behave slightly differently when logged in (e.g. search logging).
    A token that has expired (after token_hours) or is not ours is treated as a visitor: a stale token
    left in the browser must not break the public search page. Endpoints that need the user still
    refuse it (current_user)."""
    try:
        return _decode(creds)
    except HTTPException:
        return None
