"""Background document ingestion pipeline: extract -> clean -> chunk -> embed -> store."""

import asyncio
import logging
import uuid
from collections import Counter
from pathlib import Path

from sqlalchemy import delete, select, update

from app.core.locks import acquire_lock
from app.db.base import AsyncSessionLocal
from app.models import Document, DocumentAsset, DocumentChunk, Embedding
from app.services.chunking import chunk_pages
from app.services.embedding_service import embedding_service
from app.services.extraction import detect_language, extract_pages
from app.services.multimodal import describe_image_with_gemini

logger = logging.getLogger(__name__)

_running_tasks: dict[str, asyncio.Task] = {}
_INGEST_SEMAPHORE = asyncio.Semaphore(2)


def _extract_keywords(texts: list[str], top_n: int = 12) -> list[str]:
    stop = {
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "were", "have", "has",
        "not", "but", "can", "will", "your", "you", "our", "all", "any", "into", "about", "their",
        "there", "which", "when", "what", "how", "who", "why", "its", "they", "them", "also",
    }
    counter: Counter[str] = Counter()
    for t in texts[:10]:
        words = [w.lower() for w in t.replace("\n", " ").split() if w.isalnum() and len(w) > 3]
        counter.update(w for w in words if w not in stop)
    return [w for w, _ in counter.most_common(top_n)]


async def _persist_assets(
    db, doc: Document, pages: list
) -> list[DocumentAsset]:
    """Store multimodal asset metadata with page provenance; vision is optional."""
    await db.execute(delete(DocumentAsset).where(DocumentAsset.document_id == doc.id))
    await db.flush()
    raw_assets = [
        (page.page_number, asset)
        for page in pages
        for asset in getattr(page, "assets", [])
    ]
    rows: list[DocumentAsset] = []
    vision_budget = 6
    for page_num, asset in raw_assets[:200]:
        image_bytes = asset.pop("image_bytes", None)
        vision_pending = asset.pop("vision_pending", False)
        description = str(asset.get("description") or "").strip()
        data = dict(asset.get("data") or {})
        if vision_pending and image_bytes and vision_budget > 0:
            vision_budget -= 1
            vision = await describe_image_with_gemini(image_bytes, asset.get("mime_type") or "image/png")
            if vision:
                description = (description + " Vision: " + vision).strip()[:2000]
                data["vision_description"] = vision
        rows.append(
            DocumentAsset(
                document_id=doc.id,
                user_id=doc.user_id,
                page_number=asset.get("page_number") or page_num,
                kind=str(asset.get("kind") or "image")[:20],
                description=description[:2000],
                bbox=asset.get("bbox"),
                data=data,
                storage_path=asset.get("storage_path"),
                mime_type=asset.get("mime_type"),
            )
        )
    if rows:
        db.add_all(rows)
        await db.flush()
    return rows


async def process_document(document_id: uuid.UUID) -> None:
    # Cross-worker lock prevents duplicate ingestion when multiple uvicorn workers
    # see the same queued document. Brief retries let a reprocess/re-embed request
    # that arrived during another worker's ingestion take over after that job ends.
    for attempt in range(6):
        async with _INGEST_SEMAPHORE:
            async with acquire_lock(f"ingest:{document_id}") as acquired:
                if acquired:
                    await _process_document_locked(document_id)
                    return
        if attempt < 5:
            await asyncio.sleep(2)
    logger.warning("Ingestion for document %s is already running on another worker", document_id)


async def _process_document_locked(document_id: uuid.UUID) -> None:
    async with AsyncSessionLocal() as db:
        doc: Document | None = None
        start_gen: int | None = None
        try:
            result = await db.execute(
                select(Document).where(Document.id == document_id, Document.deleted_at.is_(None))
            )
            doc = result.scalar_one_or_none()
            if doc is None or doc.status not in ("queued", "processing"):
                return
            start_gen = doc.generation
            doc.status = "processing"
            doc.error_message = None
            await db.commit()

            path = Path(doc.storage_path)
            if not await asyncio.to_thread(path.exists):
                raise FileNotFoundError("Stored document file is missing from disk")

            asset_dir = path.parent / "assets"
            pages = await asyncio.to_thread(
                extract_pages, path, doc.extension, str(doc.id), asset_dir
            )
            non_empty_count = len([p for p in pages if p.text.strip()])
            asset_rows = await _persist_assets(db, doc, pages)
            chunks = await asyncio.to_thread(
                chunk_pages,
                pages,
                doc.chunk_size,
                doc.chunk_overlap,
                {"document_id": str(doc.id), "filename": doc.filename},
            )

            if not chunks:
                raise ValueError(
                    "No extractable text found. If this is a scanned PDF, OCR may not be available."
                )

            # Clear previous chunks/embeddings (reprocess)
            await db.execute(delete(Embedding).where(Embedding.document_id == doc.id))
            await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
            await db.flush()

            chunk_rows: list[DocumentChunk] = []
            for c in chunks:
                row = DocumentChunk(
                    document_id=doc.id,
                    user_id=doc.user_id,
                    chunk_index=c.chunk_index,
                    page_number=c.page_number,
                    text=c.text,
                    token_count=c.token_count,
                    metadata_={**c.metadata, "document_id": str(doc.id)},
                )
                db.add(row)
                chunk_rows.append(row)
            await db.flush()

            # Embed in batches
            batch_size = 64
            for i in range(0, len(chunk_rows), batch_size):
                batch = chunk_rows[i : i + batch_size]
                vectors = await embedding_service.embed_texts([r.text for r in batch])
                for row, vec in zip(batch, vectors, strict=True):
                    db.add(
                        Embedding(
                            chunk_id=row.id,
                            document_id=doc.id,
                            user_id=doc.user_id,
                            vector=vec,
                            model_name=embedding_service.model_name,
                        )
                    )
                await db.flush()

            # Guard against a delete or reprocess that happened while we were embedding.
            fresh_res = await db.execute(
                select(Document)
                .where(Document.id == document_id, Document.deleted_at.is_(None))
                .with_for_update()
            )
            fresh = fresh_res.scalar_one_or_none()
            if fresh is None or fresh.generation != start_gen or fresh.status != "processing":
                await db.rollback()
                if fresh is not None and fresh.generation != start_gen:
                    # A newer generation was requested; let its task pick up the work.
                    await db.execute(
                        update(Document)
                        .where(Document.id == document_id, Document.deleted_at.is_(None))
                        .values(status="queued")
                    )
                    await db.commit()
                logger.info("Discarded stale ingestion result for document %s", document_id)
                return

            full_sample = "\n".join(c.text for c in chunks[:20])
            fresh.page_count = len(pages)
            fresh.status = "ready"
            fresh.error_message = None
            fresh.metadata_ = {
                **(fresh.metadata_ or {}),
                "language": detect_language(full_sample),
                "chunk_count": len(chunks),
                "non_empty_pages": non_empty_count,
                "keywords": _extract_keywords([c.text for c in chunks]),
                "title": fresh.filename,
                "embedding_model": embedding_service.model_name,
                "asset_count": len(asset_rows),
                "asset_types": sorted({r.kind for r in asset_rows}),
            }
            await db.commit()
            logger.info("Processed document %s: %s chunks", fresh.id, len(chunks))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Ingestion failed for document %s", document_id)
            await db.rollback()
            result = await db.execute(select(Document).where(Document.id == document_id))
            fresh = result.scalar_one_or_none()
            if (
                fresh is not None
                and fresh.deleted_at is None
                and (start_gen is None or fresh.generation == start_gen)
            ):
                fresh.status = "failed"
                if isinstance(exc, ValueError | FileNotFoundError):
                    fresh.error_message = str(exc)[:1000]
                else:
                    fresh.error_message = "Document processing failed. Please check the file and try again."
                await db.commit()




def schedule_ingestion(document_id: uuid.UUID) -> asyncio.Task:
    """Schedule ingestion, superseding any in-process task for the same document."""
    key = str(document_id)
    previous = _running_tasks.get(key)
    if previous is not None and not previous.done():
        previous.cancel()

    async def _run() -> None:
        if previous is not None and not previous.done():
            try:
                await previous
            except asyncio.CancelledError:
                pass
        await process_document(document_id)

    task = asyncio.create_task(_run(), name=f"ingest-{key[:8]}")
    _running_tasks[key] = task

    def _cleanup(t: asyncio.Task) -> None:
        if _running_tasks.get(key) is t:
            _running_tasks.pop(key, None)
        if not t.cancelled() and t.exception() is not None:
            logger.error("Ingestion task raised: %s", t.exception())

    task.add_done_callback(_cleanup)
    return task


async def drain_ingestion_tasks() -> None:
    """Await in-process ingestion tasks during shutdown before closing DB/Redis pools."""
    tasks = [t for t in _running_tasks.values() if not t.done()]
    if tasks:
        logger.info("Waiting for %d ingestion task(s) to finish", len(tasks))
        await asyncio.gather(*tasks, return_exceptions=True)
