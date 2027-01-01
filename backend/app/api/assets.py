import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import Document, DocumentAsset, User

router = APIRouter(prefix="/assets", tags=["assets"])


async def _owned_asset(db: AsyncSession, user_id: uuid.UUID, asset_id: uuid.UUID) -> DocumentAsset:
    row = (
        await db.execute(
            select(DocumentAsset).where(
                DocumentAsset.id == asset_id,
                DocumentAsset.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    doc = (
        await db.execute(
            select(Document.id).where(
                Document.id == row.document_id,
                Document.user_id == user_id,
                Document.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    return row


@router.get("")
async def list_assets(
    document_id: uuid.UUID | None = None,
    kind: str | None = None,
    page_number: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=300),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(DocumentAsset)
        .join(Document, Document.id == DocumentAsset.document_id)
        .where(
            DocumentAsset.user_id == user.id,
            Document.user_id == user.id,
            Document.deleted_at.is_(None),
        )
    )
    if document_id is not None:
        stmt = stmt.where(DocumentAsset.document_id == document_id)
    if kind:
        stmt = stmt.where(DocumentAsset.kind == kind)
    if page_number is not None:
        stmt = stmt.where(DocumentAsset.page_number == page_number)
    rows = (await db.execute(stmt.order_by(DocumentAsset.page_number.asc()).limit(limit))).scalars().all()
    return [
        {
            "id": str(r.id),
            "document_id": str(r.document_id),
            "page_number": r.page_number,
            "kind": r.kind,
            "description": r.description,
            "bbox": r.bbox,
            "data": r.data,
            "mime_type": r.mime_type,
            "has_image": bool(r.storage_path),
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/{asset_id}/file")
async def get_asset_file(
    asset_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await _owned_asset(db, user.id, asset_id)
    if not asset.storage_path:
        raise HTTPException(status_code=404, detail="This asset has no stored image")
    path = Path(asset.storage_path).resolve()
    root = Path(settings.ensure_upload_dir()).resolve()
    if not path.is_file() or root not in path.parents:
        raise HTTPException(status_code=404, detail="Asset image is unavailable")
    return FileResponse(path, media_type=asset.mime_type or "application/octet-stream")
