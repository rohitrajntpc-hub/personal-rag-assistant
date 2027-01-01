import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import ActionItem, Briefing, User
from app.services.productivity_service import generate_briefing, sync_action_items_from_text

router = APIRouter(prefix="/productivity", tags=["productivity"])


class ActionCreate(BaseModel):
    text: str = Field(min_length=3, max_length=500)
    due_hint: str = Field(default="", max_length=100)


class ActionUpdate(BaseModel):
    status: str | None = Field(default=None, pattern="^(open|done|dismissed)$")
    text: str | None = Field(default=None, min_length=3, max_length=500)
    due_hint: str | None = Field(default=None, max_length=100)


class ExtractRequest(BaseModel):
    text: str = Field(min_length=3, max_length=20000)
    source_type: str = "manual"


@router.get("/actions")
async def list_actions(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=300),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(ActionItem).where(ActionItem.user_id == user.id)
    if status_filter:
        stmt = stmt.where(ActionItem.status == status_filter)
    rows = (await db.execute(stmt.order_by(ActionItem.created_at.desc()).limit(limit))).scalars().all()
    return [
        {"id": str(r.id), "text": r.text, "status": r.status, "due_hint": r.due_hint,
         "source_type": r.source_type, "confidence": r.confidence,
         "created_at": r.created_at.isoformat(), "completed_at": r.completed_at.isoformat() if r.completed_at else None}
        for r in rows
    ]


@router.post("/actions", status_code=201)
async def create_action(payload: ActionCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = ActionItem(user_id=user.id, text=payload.text.strip(), due_hint=payload.due_hint.strip(), source_type="manual", status="open", confidence=1.0)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {"id": str(row.id), "text": row.text, "status": row.status, "due_hint": row.due_hint}


@router.patch("/actions/{action_id}")
async def update_action(action_id: uuid.UUID, payload: ActionUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = (await db.execute(select(ActionItem).where(ActionItem.id == action_id, ActionItem.user_id == user.id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Action item not found")
    if payload.text is not None:
        row.text = payload.text.strip()
    if payload.due_hint is not None:
        row.due_hint = payload.due_hint.strip()
    if payload.status is not None:
        row.status = payload.status
        from datetime import UTC, datetime
        row.completed_at = datetime.now(UTC) if payload.status == "done" else None
    await db.commit()
    await db.refresh(row)
    return {
        "id": str(row.id), "text": row.text, "status": row.status, "due_hint": row.due_hint,
        "created_at": row.created_at.isoformat(),
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


@router.post("/actions/extract")
async def extract_actions(payload: ExtractRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    created = await sync_action_items_from_text(db, user.id, payload.text, source_type=payload.source_type)
    await db.commit()
    return {"created": [{"id": str(r.id), "text": r.text, "due_hint": r.due_hint} for r in created]}


@router.post("/briefings/generate")
async def create_briefing(period: str = Query(default="daily", pattern="^(daily|weekly)$"), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    briefing = await generate_briefing(db, user.id, period=period)
    return {
        "id": str(briefing.id), "period": briefing.period, "markdown": briefing.markdown,
        "sections": briefing.sections, "stats": briefing.stats,
        "range_start": briefing.range_start.isoformat(), "range_end": briefing.range_end.isoformat(),
        "created_at": briefing.created_at.isoformat(),
    }


@router.get("/briefings")
async def list_briefings(limit: int = Query(default=20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Briefing).where(Briefing.user_id == user.id).order_by(Briefing.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(r.id), "period": r.period, "stats": r.stats, "created_at": r.created_at.isoformat(), "markdown": r.markdown, "sections": r.sections} for r in rows]
