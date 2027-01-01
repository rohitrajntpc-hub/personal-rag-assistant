import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import CollectionDocument, Document, DocumentChunk, User
from app.schemas.documents import (
    DocumentChunkOut,
    DocumentListResponse,
    DocumentOut,
    DocumentPreview,
    DocumentUpdate,
)
from app.services.document_service import (
    get_user_document,
    list_user_documents,
    save_upload_and_create_document,
    soft_delete_document,
    validate_collection,
)
from app.services.ingestion_service import schedule_ingestion

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    collection_id: uuid.UUID | None = Form(default=None),
    chunk_size: int | None = Form(default=None),
    chunk_overlap: int | None = Form(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await save_upload_and_create_document(
        db=db,
        user_id=user.id,
        upload=file,
        collection_id=collection_id,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )
    schedule_ingestion(doc.id)
    return doc


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    collection_id: uuid.UUID | None = None,
    q: str | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    items, total = await list_user_documents(
        db, user.id, page, page_size, status_filter, collection_id, q
    )
    return DocumentListResponse(items=items, total=total, page=page, page_size=page_size)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await get_user_document(db, user.id, document_id)


@router.get("/{document_id}/preview", response_model=DocumentPreview)
async def preview_document(
    document_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await get_user_document(db, user.id, document_id)
    total = (
        await db.execute(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc.id)
        )
    ).scalar_one()
    chunks = (
        (
            await db.execute(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == doc.id, DocumentChunk.user_id == user.id)
                .order_by(DocumentChunk.chunk_index.asc())
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return DocumentPreview(
        document=doc,
        chunks=[DocumentChunkOut.model_validate(c) for c in chunks],
        total_chunks=total,
    )


@router.patch("/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: uuid.UUID,
    payload: DocumentUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await get_user_document(db, user.id, document_id)
    if payload.filename is not None:
        name = Path(payload.filename).name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Filename cannot be empty")
        # Preserve extension only if the new name doesn't already have one;
        # avoid double extensions (e.g. summary.docx.pdf)
        new_name_lower = name.lower()
        existing_ext = Path(name).suffix.lower()
        if not existing_ext and not new_name_lower.endswith(doc.extension):
            name = f"{name}{doc.extension}"
        if len(name) > 500:
            raise HTTPException(status_code=422, detail="Filename must be at most 500 characters")
        doc.filename = name
    if payload.collection_id is not None:
        await validate_collection(db, user.id, payload.collection_id)
        doc.collection_id = payload.collection_id
    if payload.metadata is not None:
        doc.metadata_ = {**(doc.metadata_ or {}), **payload.metadata}
    await db.commit()
    await db.refresh(doc)
    return doc


@router.post("/reembed")
async def reembed_library(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Explicitly re-chunk and re-embed all of the current user's ready documents.

    Useful after changing the embedding model. Replaces derived chunks/embeddings
    only; original uploaded files are never modified or deleted.
    """
    result = await db.execute(
        select(Document).where(
            Document.user_id == user.id,
            Document.deleted_at.is_(None),
            Document.status == "ready",
        )
    )
    docs = list(result.scalars().all())
    for doc in docs:
        if Path(doc.storage_path).exists():
            doc.status = "queued"
            doc.generation += 1
            doc.error_message = None
    await db.commit()
    queued_ids = [str(doc.id) for doc in docs if Path(doc.storage_path).exists()]
    for doc in docs:
        if str(doc.id) in queued_ids:
            schedule_ingestion(doc.id)
    return {"queued": len(queued_ids), "document_ids": queued_ids}


@router.post("/{document_id}/reprocess", response_model=DocumentOut)
async def reprocess_document(
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await get_user_document(db, user.id, document_id)
    path = Path(doc.storage_path)
    if not path.exists():
        raise HTTPException(status_code=410, detail="Original file is missing on disk; please upload again.")
    doc.status = "queued"
    doc.generation += 1
    doc.error_message = None
    await db.commit()
    await db.refresh(doc)
    schedule_ingestion(doc.id)
    return doc


@router.post("/{document_id}/reassign-collection", response_model=DocumentOut)
async def reassign_collection(
    document_id: uuid.UUID,
    collection_id: uuid.UUID | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await get_user_document(db, user.id, document_id)
    if collection_id is not None:
        await validate_collection(db, user.id, collection_id)
    await db.execute(delete(CollectionDocument).where(CollectionDocument.document_id == doc.id))
    doc.collection_id = collection_id
    if collection_id is not None:
        db.add(CollectionDocument(collection_id=collection_id, document_id=doc.id))
    await db.commit()
    await db.refresh(doc)
    return doc


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await get_user_document(db, user.id, document_id)
    await soft_delete_document(db, doc)
    return None
