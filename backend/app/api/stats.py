import asyncio

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import func, select, text, true
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.redis import get_redis
from app.db.base import get_db
from app.models import (
    Collection,
    Conversation,
    Document,
    DocumentChunk,
    Memory,
    Message,
    UsageLog,
    User,
)
from app.services.llm_service import llm_service

router = APIRouter(tags=["health", "stats"])


@router.get("/health")
async def health():
    return {"status": "ok", "service": "personal-rag-assistant"}


@router.get("/health/ready")
async def ready(db: AsyncSession = Depends(get_db)):
    try:
        async with asyncio.timeout(3):
            await db.execute(text("SELECT 1"))
    except (OSError, TimeoutError, SQLAlchemyError):
        return JSONResponse(status_code=503, content={"status": "not_ready", "database": "unavailable"})

    redis = get_redis()
    redis_status = "disabled"
    if redis is not None:
        try:
            async with asyncio.timeout(1):
                redis_status = "ok" if await redis.ping() else "unavailable"
        except (OSError, TimeoutError, RedisError):
            redis_status = "unavailable"
    return {
        "status": "ready", "database": "ok", "redis": redis_status,
        "llm_configured": llm_service.is_configured(),
    }


@router.get("/stats/overview")
async def stats_overview(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    uid = user.id
    documents = (
        select(
            func.count().label("documents_total"),
            func.count().filter(Document.status == "ready").label("documents_ready"),
            func.count().filter(Document.status.in_(["queued", "processing"])).label("documents_processing"),
            func.coalesce(func.sum(Document.size_bytes), 0).label("storage_bytes"),
        )
        .where(Document.user_id == uid, Document.deleted_at.is_(None))
        .subquery()
    )
    usage = (
        select(
            func.count().filter(UsageLog.event_type.like("chat_%")).label("chat_calls"),
            func.count().filter(UsageLog.event_type == "search").label("search_calls"),
            func.count().filter(
                (UsageLog.event_type == "chat_message") & (UsageLog.details["fallback"].astext == "true")
                | (UsageLog.event_type == "chat_retrieval_only") & UsageLog.details["reason"].astext.is_not(None)
            ).label("fallback_calls"),
        )
        .where(UsageLog.user_id == uid)
        .subquery()
    )
    stmt = (
        select(
            *documents.c,
            *usage.c,
            select(func.count()).where(DocumentChunk.user_id == uid).scalar_subquery().label("chunks"),
            select(func.count()).where(Collection.user_id == uid, Collection.deleted_at.is_(None))
            .scalar_subquery().label("collections"),
            select(func.count()).where(Conversation.user_id == uid, Conversation.deleted_at.is_(None))
            .scalar_subquery().label("conversations"),
            select(func.count()).where(Memory.user_id == uid, Memory.deleted_at.is_(None))
            .scalar_subquery().label("memories"),
            select(func.count()).where(Message.user_id == uid).scalar_subquery().label("messages"),
        )
        .select_from(documents.join(usage, true()))
    )
    counts = (await db.execute(stmt)).mappings().one()
    return {
        **counts,
        "llm_configured": llm_service.is_configured(),
        "configured_providers": llm_service.available_providers(),
    }
