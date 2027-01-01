import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import UsageLog, User
from app.schemas.search import SearchHistoryItem, SearchResponse, SearchResult
from app.services.retrieval_service import make_snippet, search_chunks

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchResponse)
async def advanced_search(
    q: str = Query(min_length=1, max_length=500),
    mode: str = Query(default="hybrid", pattern="^(semantic|keyword|hybrid)$"),
    document_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    started = time.perf_counter()
    if date_from is not None and date_from.tzinfo is None:
        date_from = date_from.replace(tzinfo=UTC)
    if date_to is not None and date_to.tzinfo is None:
        date_to = date_to.replace(tzinfo=UTC)
    results = await search_chunks(
        db,
        user.id,
        q,
        mode=mode,
        top_k=limit,
        fetch_k=max(30, limit * 2),
        document_ids=[str(document_id)] if document_id else None,
        collection_id=collection_id,
        date_from=date_from,
        date_to=date_to,
    )
    took_ms = round((time.perf_counter() - started) * 1000, 2)
    items = [
        SearchResult(
            chunk_id=uuid.UUID(r.chunk_id),
            document_id=uuid.UUID(r.document_id),
            filename=r.filename,
            page_number=r.page_number,
            snippet=make_snippet(r.text, q, max_len=320, highlight=True),
            text=r.text,
            score=r.score,
            vector_score=r.vector_score,
            keyword_score=r.keyword_score,
            created_at=r.created_at,
        )
        for r in results
    ]
    if q.strip():
        db.add(
            UsageLog(
                user_id=user.id,
                event_type="search",
                details={"query": q.strip()[:200], "mode": mode, "result_count": len(items)},
            )
        )
        await db.commit()
    return SearchResponse(query=q, mode=mode, total=len(items), results=items, took_ms=took_ms)


@router.get("/history", response_model=list[SearchHistoryItem])
async def search_history(
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(UsageLog)
        .where(UsageLog.user_id == user.id, UsageLog.event_type == "search")
        .order_by(UsageLog.created_at.desc())
        .limit(limit)
    )
    logs = list(result.scalars().all())
    return [
        SearchHistoryItem(
            query=str((log_item.details or {}).get("query", "")),
            mode=str((log_item.details or {}).get("mode", "hybrid")),
            created_at=log_item.created_at,
        )
        for log_item in logs
        if log_item.details.get("query")
    ]
