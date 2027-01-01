import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import app.db.base as db_base
from app.api import (
    agents,
    assets,
    auth,
    chat,
    collections,
    comparisons,
    conversations,
    documents,
    graph,
    memories,
    productivity,
    research,
    resume,
    search,
    security,
    stats,
    study,
    users,
    verification,
    voice,
)
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.observability import TimingMiddleware

configure_logging(settings.debug)
logger = logging.getLogger(__name__)


async def warm_local_embeddings() -> None:
    from app.services.embedding_service import embedding_service

    started = time.perf_counter()
    try:
        await embedding_service.embed_texts(["warmup"])
        logger.info("Local embedding model ready in %.1fs", time.perf_counter() - started)
    except Exception:
        logger.exception("Failed to preload local embedding model; ingestion will retry per document")


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    settings.ensure_upload_dir()
    logger.info("Starting %s (%s)", settings.app_name, settings.environment)
    warmup_task = asyncio.create_task(warm_local_embeddings()) if settings.embedding_provider == "local" else None

    # Recover uploads interrupted by a restart/scale-down instead of leaving them
    # stuck in "queued"/"processing" forever. Only "processing" documents untouched
    # for 5+ minutes are re-queued, so another healthy worker's live job is not disrupted.
    try:
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import and_, or_, select

        from app.core.locks import acquire_lock
        from app.db.base import AsyncSessionLocal
        from app.models import Document
        from app.services.ingestion_service import schedule_ingestion

        async with acquire_lock("startup:recovery") as leader:
            if not leader:
                logger.info("Another worker is handling startup ingestion recovery")
            else:
                stale_cutoff = datetime.now(UTC) - timedelta(minutes=5)
                async with AsyncSessionLocal() as db:
                    rows = await db.execute(
                        select(Document.id).where(
                            Document.deleted_at.is_(None),
                            or_(
                                Document.status == "queued",
                                and_(Document.status == "processing", Document.updated_at < stale_cutoff),
                            ),
                        ).limit(200)
                    )
                    stale_ids = list(rows.scalars().all())
                for doc_id in stale_ids:
                    schedule_ingestion(doc_id)
                if stale_ids:
                    logger.info("Re-queued %d interrupted ingestion task(s)", len(stale_ids))
    except Exception:  # noqa: BLE001
        logger.exception("Failed to recover interrupted ingestion tasks")
    try:
        yield
    finally:
        from app.core.redis import close_redis
        from app.services.chat_service import drain_background_tasks
        from app.services.ingestion_service import drain_ingestion_tasks

        await drain_background_tasks()
        await drain_ingestion_tasks()
        if warmup_task is not None:
            await warmup_task
        await close_redis()
        await db_base.engine.dispose()
        logger.info("Shutdown complete")


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Personal AI RAG Assistant - private knowledge management, chat with citations, memory and agents.",
    lifespan=lifespan,
)

app.add_middleware(TimingMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    message = "Invalid input"
    if errors:
        first = errors[0]
        loc = ".".join(str(p) for p in first.get("loc", []) if p not in ("body", "query"))
        message = f"{loc}: {first.get('msg', 'invalid value')}" if loc else first.get("msg", message)
    return JSONResponse(status_code=422, content={"detail": message})


for r in (
    auth.router,
    users.router,
    documents.router,
    collections.router,
    conversations.router,
    chat.router,
    memories.router,
    search.router,
    agents.router,
    stats.router,
    verification.router,
    assets.router,
    comparisons.router,
    graph.router,
    research.router,
    resume.router,
    productivity.router,
    security.router,
    study.router,
    voice.router,
):
    app.include_router(r, prefix="/api")


@app.get("/health", tags=["health"])
async def root_health():
    return {"status": "ok"}
