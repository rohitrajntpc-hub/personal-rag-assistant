"""Shared FastAPI dependencies (auth, rate limiting)."""

import ipaddress
import logging
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import UTC

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.redis import get_redis
from app.core.security import decode_token
from app.db.base import get_db
from app.models import User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
        user_id = uuid.UUID(payload["sub"])
        iat = payload.get("iat")
    except (ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    result = await db.execute(
        select(User)
        .where(User.id == user_id, User.deleted_at.is_(None), User.is_active.is_(True))
        .options(selectinload(User.profile))
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    # If the user's password has been changed, reject access tokens issued before the change.
    if user.password_changed_at is not None and iat is not None:
        changed_at = user.password_changed_at
        if changed_at.tzinfo is None:
            changed_at = changed_at.replace(tzinfo=UTC)
        if float(iat) < changed_at.timestamp():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Access token issued before password change",
                headers={"WWW-Authenticate": "Bearer"},
            )
    return user


logger = logging.getLogger(__name__)

_RATE_LIMIT_SCRIPT = """
local c = redis.call("INCR", KEYS[1])
if c == 1 then
  redis.call("EXPIRE", KEYS[1], ARGV[1])
end
return c
"""


class RateLimiter:
    """Fixed-window limiter shared through Redis, with bounded in-process fallback."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self.use_redis: bool = True
        self._max_keys: int = 10_000

    def check(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window_seconds:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        # Bound memory if flooded with unique keys (e.g. spoofed IPs)
        if len(self._hits) > self._max_keys:
            for stale_key in [k for k, dq in self._hits.items() if not dq or now - dq[-1] > window_seconds][
                : self._max_keys // 2
            ]:
                self._hits.pop(stale_key, None)
            if len(self._hits) > self._max_keys:
                for oldest in sorted(self._hits, key=lambda k: self._hits[k][-1])[: self._max_keys // 2]:
                    self._hits.pop(oldest, None)
        return True

    async def check_async(self, key: str, limit: int, window_seconds: int) -> bool:
        if self.use_redis:
            client = get_redis()
            if client is not None:
                try:
                    count = await client.eval(_RATE_LIMIT_SCRIPT, 1, f"rag:rl:{key}", window_seconds)
                    return int(count) <= limit
                except Exception:  # noqa: BLE001
                    logger.warning("Redis rate limiter unavailable; using in-process fallback")
        return self.check(key, limit, window_seconds)


rate_limiter = RateLimiter()


def rate_limit(bucket: str, limit: int | None = None, window: int | None = None) -> Callable:
    async def dependency(request: Request, user: User = Depends(get_current_user)) -> None:
        lim = limit or settings.rate_limit_requests
        win = window or settings.rate_limit_window_seconds
        key = f"{bucket}:{user.id}"
        if not await rate_limiter.check_async(key, lim, win):
            raise HTTPException(status_code=429, detail="Rate limit exceeded. Please slow down.")
    return dependency


def _is_trusted_proxy(ip: str) -> bool:
    for network in settings.trusted_proxy_ips:
        try:
            if ipaddress.ip_address(ip) in ipaddress.ip_network(network, strict=False):
                return True
        except ValueError:
            continue
    return False


def client_ip(request: Request) -> str:
    """Only honor X-Forwarded-For from explicitly trusted reverse proxies."""
    peer = request.client.host if request.client else "unknown"
    if peer != "unknown" and _is_trusted_proxy(peer):
        forwarded = request.headers.get("x-forwarded-for", "")
        for candidate in reversed([c.strip() for c in forwarded.split(",") if c.strip()]):
            try:
                ipaddress.ip_address(candidate)
            except ValueError:
                continue
            if not _is_trusted_proxy(candidate):
                return candidate
    return peer


def ip_rate_limit(bucket: str, limit: int = 20, window: int = 60) -> Callable:
    async def dependency(request: Request) -> None:
        ip = client_ip(request)
        if not await rate_limiter.check_async(f"{bucket}:ip:{ip}", limit, window):
            raise HTTPException(status_code=429, detail="Too many requests. Please try again later.")
    return dependency
