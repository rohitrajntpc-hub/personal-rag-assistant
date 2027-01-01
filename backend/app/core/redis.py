"""Shared async Redis client with fail-open behavior.

Redis shares rate limits across uvicorn workers. Requests use an in-process limiter when Redis is unavailable.
"""

import asyncio
import logging

import redis.asyncio as aioredis

from app.core.config import settings

logger = logging.getLogger(__name__)

_client: aioredis.Redis | None = None
_client_loop: asyncio.AbstractEventLoop | None = None


def get_redis() -> aioredis.Redis | None:
    """Return a Redis client bound to the current event loop (fail-open)."""
    global _client, _client_loop
    if not settings.redis_url:
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _client is not None and loop is not None and _client_loop is not loop:
        # Async Redis connections cannot be reused across event loops.
        _client = None
        _client_loop = None
    if _client is None:
        try:
            _client = aioredis.Redis.from_url(
                settings.redis_url,
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=2.0,
                health_check_interval=30,
            )
            _client_loop = loop
        except Exception:  # noqa: BLE001
            logger.warning("Redis unavailable; using in-process coordination")
            return None
    return _client


async def close_redis() -> None:
    global _client, _client_loop
    if _client is not None:
        try:
            await _client.aclose()
        except Exception:  # noqa: BLE001
            logger.warning("Failed to close Redis client cleanly")
        finally:
            _client = None
            _client_loop = None
