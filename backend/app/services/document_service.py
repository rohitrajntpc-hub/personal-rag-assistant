"""Document storage, validation, upload and CRUD helpers."""

import hashlib
import re
import uuid
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.models import (
    Collection,
    CollectionDocument,
    Document,
    DocumentChunk,
    Embedding,
)


def sanitize_filename(filename: str) -> str:
    name = Path(filename or "document").name
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", name).strip().strip(".")
    return name[:200] or "document"


def get_extension(filename: str) -> str:
    return Path(filename).suffix.lower()


async def validate_collection(db: AsyncSession, user_id: uuid.UUID, collection_id: uuid.UUID | None):
    if collection_id is None:
        return None
    result = await db.execute(
        select(Collection).where(
            Collection.id == collection_id,
            Collection.user_id == user_id,
            Collection.deleted_at.is_(None),
        )
    )
    col = result.scalar_one_or_none()
    if col is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    return col


def _write_upload(path: Path, file: BinaryIO, max_bytes: int) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("wb") as output:
        while chunk := file.read(1024 * 1024):
            size += len(chunk)
            if size > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"File exceeds maximum size of {settings.effective_max_upload_mb:g} MB",
                )
            digest.update(chunk)
            output.write(chunk)
    return size, digest.hexdigest()


async def _find_duplicate(db: AsyncSession, user_id: uuid.UUID, digest: str) -> Document | None:
    return await db.scalar(
        select(Document).where(Document.user_id == user_id, Document.sha256 == digest, Document.deleted_at.is_(None))
    )


def _duplicate_response(existing: Document) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "duplicate_document",
            "message": f"Document '{existing.filename}' with identical content already exists.",
            "existing_document_id": str(existing.id),
            "existing_filename": existing.filename,
        },
    )


async def save_upload_and_create_document(
    db: AsyncSession,
    user_id: uuid.UUID,
    upload: UploadFile,
    collection_id: uuid.UUID | None = None,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> Document:
    filename = sanitize_filename(upload.filename or "")
    ext = get_extension(filename)
    if ext not in settings.allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(settings.allowed_extensions)}",
        )
    await validate_collection(db, user_id, collection_id)

    upload_root = settings.ensure_upload_dir()
    user_dir = upload_root / str(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    doc_id = uuid.uuid4()
    storage_path = user_dir / f"{doc_id}{ext}"

    try:
        total_bytes, digest = await run_in_threadpool(
            _write_upload, storage_path, upload.file, settings.max_upload_size_bytes
        )
    except OSError as exc:
        storage_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Failed to store file") from exc
    except BaseException:
        storage_path.unlink(missing_ok=True)
        raise

    if total_bytes == 0:
        storage_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    try:
        existing = await _find_duplicate(db, user_id, digest)
        if existing is not None:
            raise _duplicate_response(existing)
    except BaseException:
        storage_path.unlink(missing_ok=True)
        raise

    cs = chunk_size or settings.default_chunk_size
    co = chunk_overlap if chunk_overlap is not None else settings.default_chunk_overlap
    cs = max(200, min(int(cs), 8000))
    co = max(0, min(int(co), cs // 2))

    doc = Document(
        id=doc_id,
        user_id=user_id,
        collection_id=collection_id,
        filename=filename,
        storage_path=str(storage_path),
        content_type=upload.content_type or "application/octet-stream",
        extension=ext,
        size_bytes=total_bytes,
        sha256=digest,
        status="queued",
        chunk_size=cs,
        chunk_overlap=co,
        metadata_={},
    )
    try:
        db.add(doc)
        await db.flush()
        if collection_id is not None:
            db.add(CollectionDocument(collection_id=collection_id, document_id=doc.id))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        storage_path.unlink(missing_ok=True)
        existing = await _find_duplicate(db, user_id, digest)
        if existing is not None:
            raise _duplicate_response(existing) from None
        raise
    except BaseException:
        await db.rollback()
        storage_path.unlink(missing_ok=True)
        raise
    await db.refresh(doc)
    return doc


async def get_user_document(
    db: AsyncSession, user_id: uuid.UUID, document_id: uuid.UUID
) -> Document:
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
            Document.deleted_at.is_(None),
        )
    )
    doc = result.scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


async def soft_delete_document(db: AsyncSession, doc: Document) -> None:
    now = func.now()
    doc.deleted_at = now
    doc.status = "deleted"
    await db.execute(delete(Embedding).where(Embedding.document_id == doc.id))
    await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
    await db.execute(
        delete(CollectionDocument).where(CollectionDocument.document_id == doc.id)
    )
    await db.commit()


async def list_user_documents(
    db: AsyncSession,
    user_id: uuid.UUID,
    page: int = 1,
    page_size: int = 20,
    status_filter: str | None = None,
    collection_id: uuid.UUID | None = None,
    q: str | None = None,
) -> tuple[list[Document], int]:
    conditions = [Document.user_id == user_id, Document.deleted_at.is_(None)]
    if status_filter:
        conditions.append(Document.status == status_filter)
    if collection_id is not None:
        conditions.append(
            or_(
                Document.collection_id == collection_id,
                Document.id.in_(
                    select(CollectionDocument.document_id).where(
                        CollectionDocument.collection_id == collection_id
                    )
                ),
            )
        )
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(Document.filename.ilike(f"%{escaped}%", escape="\\"))

    count_q = select(func.count(Document.id)).where(*conditions)
    total = (await db.execute(count_q)).scalar_one()
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    items_q = (
        select(Document)
        .where(*conditions)
        .order_by(Document.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list((await db.execute(items_q)).scalars().all())
    return items, total
