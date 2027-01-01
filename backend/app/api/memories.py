import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.observability import audit, get_request_ip
from app.db.base import get_db
from app.models import Memory, MemoryHistory, User
from app.schemas.memory import (
    MemoryCreate,
    MemoryHistoryOut,
    MemoryOut,
    MemorySupersedeRequest,
    MemoryUpdate,
)
from app.services.memory_service import (
    canonical_category,
    estimate_importance,
    extract_keywords,
    find_contradictions,
    record_memory_history,
)

router = APIRouter(prefix="/memories", tags=["memories"])


async def _get_owned(db: AsyncSession, user_id: uuid.UUID, memory_id: uuid.UUID) -> Memory:
    result = await db.execute(
        select(Memory).where(
            Memory.id == memory_id, Memory.user_id == user_id, Memory.deleted_at.is_(None)
        )
    )
    mem = result.scalar_one_or_none()
    if mem is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    return mem


@router.get("", response_model=list[MemoryOut])
async def list_memories(
    category: str | None = None,
    q: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    include_archived: bool = False,
    importance_min: float | None = Query(default=None, ge=0.0, le=1.0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conditions = [Memory.user_id == user.id, Memory.deleted_at.is_(None)]
    # Explicitly filtering for archived memories must not be cancelled out by the
    # default active-only exclusion.
    if not include_archived and status_filter != "archived":
        conditions.extend([Memory.status != "archived", Memory.superseded_by.is_(None)])
    if status_filter:
        conditions.append(Memory.status == status_filter)
    if category:
        conditions.append(Memory.category == canonical_category(category))
    if q:
        conditions.append(Memory.content.ilike(f"%{q}%"))
    if importance_min is not None:
        conditions.append(Memory.importance >= importance_min)
    result = await db.execute(
        select(Memory)
        .where(*conditions)
        .order_by(Memory.importance.desc(), Memory.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(result.scalars().all())


@router.get("/insights")
async def memory_insights(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(
        select(Memory.category, Memory.status, func.count(Memory.id))
        .where(Memory.user_id == user.id, Memory.deleted_at.is_(None))
        .group_by(Memory.category, Memory.status)
    )).all()
    all_active = list((await db.execute(
        select(Memory).where(Memory.user_id == user.id, Memory.deleted_at.is_(None))
    )).scalars().all())
    conflicts = []
    for i, a in enumerate(all_active):
        if a.status == "archived" or a.superseded_by is not None:
            continue
        for b in all_active[i + 1:]:
            if b.status == "archived" or b.superseded_by is not None:
                continue
            score = max(
                _pair_score(a.content, b.content),
                _pair_score(b.content, a.content),
            )
            if score >= 0.45:
                conflicts.append({
                    "a": {"id": str(a.id), "content": a.content, "category": a.category},
                    "b": {"id": str(b.id), "content": b.content, "category": b.category},
                    "score": score,
                })
    counts = {"total": len(all_active), "by_category": {}, "by_status": {}}
    for cat, st, n in rows:
        counts["by_category"][canonical_category(cat)] = counts["by_category"].get(canonical_category(cat), 0) + int(n)
        counts["by_status"][st] = counts["by_status"].get(st, 0) + int(n)
    return {"counts": counts, "conflicts": conflicts[:20]}


def _pair_score(new_text: str, existing_text: str) -> float:
    from app.core.text_utils import contradiction_score
    return contradiction_score(new_text, existing_text)


@router.post("", response_model=MemoryOut, status_code=status.HTTP_201_CREATED)
async def create_memory(
    payload: MemoryCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    content = payload.content.strip()
    existing = await db.execute(
        select(Memory).where(
            Memory.user_id == user.id,
            Memory.deleted_at.is_(None),
            Memory.content == content,
        )
    )
    found = existing.scalar_one_or_none()
    if found is not None:
        return found
    active = list((await db.execute(
        select(Memory).where(Memory.user_id == user.id, Memory.deleted_at.is_(None))
    )).scalars().all())
    importance = (
        payload.importance
        if "importance" in payload.model_fields_set
        else estimate_importance(content, payload.category, payload.confidence)
    )
    mem = Memory(
        user_id=user.id,
        category=canonical_category(payload.category),
        content=content,
        confidence=payload.confidence,
        importance=importance,
        status=payload.status,
        source_type="manual",
        keywords=extract_keywords(content),
        last_used_at=datetime.now(UTC),
    )
    db.add(mem)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A memory with this content already exists") from exc
    await record_memory_history(db, mem, "created", note="Created manually")
    for old, score in find_contradictions(content, active):
        old.superseded_by = mem.id
        old.status = "archived"
        await record_memory_history(
            db, old, "superseded", old_content=old.content, old_category=old.category,
            note=f"Contradicted by a newer memory (score {score:.2f})",
        )
    await audit(
        db, "memory.create", user_id=user.id, resource_type="memory", resource_id=str(mem.id),
        metadata={"category": mem.category, "importance": mem.importance},
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(mem)
    return mem


@router.post("/{memory_id}/supersede", response_model=MemoryOut)
async def supersede_memory(
    memory_id: uuid.UUID,
    payload: MemorySupersedeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Mark an older memory as contradicted by a newer one (manual resolution)."""
    newer = await _get_owned(db, user.id, memory_id)
    older = await _get_owned(db, user.id, payload.supersedes_id)
    if newer.id == older.id:
        raise HTTPException(status_code=400, detail="A memory cannot supersede itself")
    older.superseded_by = newer.id
    older.status = "archived"
    await record_memory_history(
        db, older, "superseded", old_content=older.content, old_category=older.category,
        note=payload.note or f"Manually superseded by {newer.content[:120]}",
    )
    await audit(
        db, "memory.supersede", user_id=user.id, resource_type="memory", resource_id=str(older.id),
        metadata={"superseded_by": str(newer.id)},
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(newer)
    return newer


@router.patch("/{memory_id}", response_model=MemoryOut)
async def update_memory(
    memory_id: uuid.UUID,
    payload: MemoryUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    mem = await _get_owned(db, user.id, memory_id)
    old_content, old_category = mem.content, mem.category
    if payload.category is not None:
        mem.category = canonical_category(payload.category)
    if payload.content is not None:
        duplicate = await db.execute(
            select(Memory.id).where(
                Memory.user_id == user.id,
                Memory.deleted_at.is_(None),
                Memory.content == payload.content,
                Memory.id != mem.id,
            )
        )
        if duplicate.scalar_one_or_none() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A memory with this content already exists")
        mem.content = payload.content
        mem.keywords = extract_keywords(mem.content)
    if payload.confidence is not None:
        mem.confidence = payload.confidence
    if payload.importance is not None:
        mem.importance = payload.importance
    elif payload.content is not None or payload.category is not None:
        mem.importance = estimate_importance(mem.content, mem.category, mem.confidence)
    if payload.status is not None:
        mem.status = payload.status
    changed = old_content != mem.content or old_category != mem.category
    if changed:
        try:
            await record_memory_history(
                db, mem, "edited", old_content=old_content, old_category=old_category,
                note="Manual edit",
            )
        except IntegrityError as exc:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A memory with this content already exists") from exc
    if payload.status and payload.status != "approved":
        await record_memory_history(db, mem, payload.status, old_content=old_content, old_category=old_category)
    await audit(
        db, "memory.update", user_id=user.id, resource_type="memory", resource_id=str(mem.id),
        metadata={"changed": changed, "status": mem.status},
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(mem)
    return mem


@router.post("/{memory_id}/approve", response_model=MemoryOut)
async def approve_memory(
    memory_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    mem = await _get_owned(db, user.id, memory_id)
    mem.status = "approved"
    await record_memory_history(db, mem, "approved", note="Approved by user")
    await audit(
        db, "memory.approve", user_id=user.id, resource_type="memory", resource_id=str(mem.id),
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(mem)
    return mem


@router.post("/{memory_id}/archive", response_model=MemoryOut)
async def archive_memory(
    memory_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    mem = await _get_owned(db, user.id, memory_id)
    mem.status = "archived"
    await record_memory_history(db, mem, "archived", note="Archived by user")
    await audit(
        db, "memory.archive", user_id=user.id, resource_type="memory", resource_id=str(mem.id),
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(mem)
    return mem


@router.post("/{memory_id}/restore", response_model=MemoryOut)
async def restore_memory(
    memory_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    mem = await _get_owned(db, user.id, memory_id)
    mem.status = "approved"
    mem.superseded_by = None
    await record_memory_history(db, mem, "restored", note="Restored by user")
    await db.commit()
    await db.refresh(mem)
    return mem


@router.get("/{memory_id}/history", response_model=list[MemoryHistoryOut])
async def memory_history(
    memory_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned(db, user.id, memory_id)
    rows = await db.execute(
        select(MemoryHistory)
        .where(MemoryHistory.user_id == user.id, MemoryHistory.memory_id == memory_id)
        .order_by(MemoryHistory.created_at.asc())
    )
    return list(rows.scalars().all())


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(
    memory_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    mem = await _get_owned(db, user.id, memory_id)
    mem.deleted_at = datetime.now(UTC)
    await record_memory_history(db, mem, "deleted", note="Soft-deleted by user")
    await audit(
        db, "memory.delete", user_id=user.id, resource_type="memory", resource_id=str(mem.id),
        ip_address=get_request_ip(request),
    )
    await db.commit()
    return None
