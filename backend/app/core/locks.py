"""Cross-worker coordination through PostgreSQL transaction advisory locks."""

import hashlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

# Coordination holds a connection across work that needs the regular database pool.
_lock_engine = create_async_engine(settings.database_url, poolclass=NullPool)


def _advisory_key(name: str) -> int:
    return int(hashlib.sha256(name.encode()).hexdigest()[:15], 16)


@asynccontextmanager
async def acquire_lock(name: str) -> AsyncGenerator[bool, None]:
    """Use the same lock across all workers, regardless of Redis availability."""
    async with _lock_engine.begin() as conn:
        result = await conn.execute(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _advisory_key(name)}
        )
        yield bool(result.scalar_one())
