from __future__ import annotations

import hmac
import hashlib
import json
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, update

from core.config import settings
from db.session import AsyncSessionLocal
from models import AuthSession


bearer_scheme = HTTPBearer(auto_error=False)
_request_times: dict[tuple[str, str, str], deque[float]] = defaultdict(deque)
_auth_ip_times: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def _configured_tokens() -> dict[str, str]:
    try:
        value = json.loads(settings.CITERAG_AUTH_TOKENS)
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        str(subject): token
        for subject, token in value.items()
        if isinstance(subject, str) and 0 < len(subject) <= 128
        and not any(ord(char) < 32 for char in subject)
        and isinstance(token, str) and token
    }


async def require_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Authentication required", headers={"WWW-Authenticate": "Bearer"})
    token = credentials.credentials
    for subject, configured in _configured_tokens().items():
        if hmac.compare_digest(token, configured):
            return subject
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    async with AsyncSessionLocal() as session:
        auth_session = (await session.execute(select(AuthSession).where(
            AuthSession.token_hash == token_hash,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(timezone.utc),
        ))).scalar_one_or_none()
        if auth_session is not None:
            return str(auth_session.user_id)
    raise HTTPException(status_code=401, detail="Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})


async def enforce_ask_limit(request: Request, user_id: str = Depends(require_user)) -> str:
    _consume("ask", user_id, request, settings.ASK_RATE_LIMIT_PER_MINUTE, 60)
    return user_id


async def enforce_upload_limit(request: Request, user_id: str = Depends(require_user)) -> str:
    _consume("upload", user_id, request, settings.UPLOAD_RATE_LIMIT_PER_HOUR, 3600)
    return user_id


def _consume(kind: str, user_id: str, request: Request, limit: int, window: int) -> None:
    now = time.monotonic()
    ip = request.client.host if request.client else "unknown"
    for key in ((kind, "user", user_id), (kind, "ip", ip)):
        bucket = _request_times[key]
        while bucket and bucket[0] <= now - window:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Request limit reached; try again later",
                headers={"Retry-After": str(max(1, int(window - (now - bucket[0]))))},
            )
    _request_times[(kind, "user", user_id)].append(now)
    _request_times[(kind, "ip", ip)].append(now)


def reset_rate_limits() -> None:
    _request_times.clear()
    _auth_ip_times.clear()


def enforce_auth_rate_limit(request: Request, kind: str) -> None:
    now = time.monotonic()
    ip = request.client.host if request.client else "unknown"
    bucket = _auth_ip_times[(kind, ip)]
    window = 60
    while bucket and bucket[0] <= now - window:
        bucket.popleft()
    if len(bucket) >= settings.AUTH_RATE_LIMIT_PER_MINUTE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Authentication limit reached; try again later",
            headers={"Retry-After": str(max(1, int(window - (now - bucket[0]))))},
        )
    bucket.append(now)


def make_session_token() -> tuple[str, str, datetime]:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.AUTH_SESSION_TTL_HOURS)
    return token, token_hash, expires_at


async def revoke_session_token(token: str) -> None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    async with AsyncSessionLocal() as session:
        await session.execute(update(AuthSession).where(
            AuthSession.token_hash == token_hash,
            AuthSession.revoked_at.is_(None),
        ).values(revoked_at=datetime.now(timezone.utc)))
        await session.commit()
