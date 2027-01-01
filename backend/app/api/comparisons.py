import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, rate_limit
from app.core.observability import audit, get_request_ip
from app.db.base import get_db
from app.models import DocumentComparison, User
from app.services.comparison_service import compare_documents

router = APIRouter(prefix="/comparisons", tags=["comparisons"])


class CompareRequest(BaseModel):
    document_ids: list[str] = Field(min_length=2, max_length=5)
    title: str = Field(default="", max_length=250)


def _serialize(row: DocumentComparison) -> dict:
    return {
        "id": str(row.id),
        "title": row.title,
        "document_ids": row.document_ids,
        "markdown": row.markdown,
        "similarities": row.similarities,
        "differences": row.differences,
        "contradictions": row.contradictions,
        "facts": row.facts,
        "citations": row.citations,
        "created_at": row.created_at.isoformat(),
    }


@router.post("", status_code=201, dependencies=[Depends(rate_limit("compare", 10, 60))])
@router.post("/", status_code=201, dependencies=[Depends(rate_limit("compare", 10, 60))], include_in_schema=False)
async def create_comparison(
    payload: CompareRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await compare_documents(db, user.id, payload.document_ids, title=payload.title)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await audit(db, "comparison.create", user_id=user.id, resource_type="comparison", resource_id=str(row.id), ip_address=get_request_ip(request))
    await db.commit()
    return _serialize(row)


@router.get("")
@router.get("/", include_in_schema=False)
async def list_comparisons(
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(DocumentComparison)
            .where(DocumentComparison.user_id == user.id)
            .order_by(DocumentComparison.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id), "title": r.title, "document_ids": r.document_ids,
            "similarity_count": len(r.similarities), "difference_count": len(r.differences),
            "contradiction_count": len(r.contradictions), "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/{comparison_id}")
async def get_comparison(
    comparison_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(DocumentComparison).where(
                DocumentComparison.id == comparison_id, DocumentComparison.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Comparison not found")
    return _serialize(row)


@router.get("/{comparison_id}/export")
async def export_comparison(
    comparison_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(DocumentComparison).where(
                DocumentComparison.id == comparison_id, DocumentComparison.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Comparison not found")
    return PlainTextResponse(row.markdown, media_type="text/markdown", headers={"Content-Disposition": 'attachment; filename="comparison.md"'})


@router.delete("/{comparison_id}", status_code=204)
async def delete_comparison(
    comparison_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        delete(DocumentComparison).where(
            DocumentComparison.id == comparison_id, DocumentComparison.user_id == user.id
        )
    )
    if res.rowcount == 0:
        raise HTTPException(status_code=404, detail="Comparison not found")
    await audit(db, "comparison.delete", user_id=user.id, resource_type="comparison", resource_id=str(comparison_id), ip_address=get_request_ip(request))
    await db.commit()
    return None
