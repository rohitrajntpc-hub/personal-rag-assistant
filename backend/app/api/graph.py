import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import Document, GraphEntity, User
from app.services.graph_service import (
    add_relationship,
    build_graph_from_sources,
    delete_relationship_soft,
    get_graph_snapshot,
    get_or_create_entity,
    merge_entities,
)

router = APIRouter(prefix="/graph", tags=["graph"])


class EntityCreate(BaseModel):
    name: str = Field(min_length=2, max_length=250)
    entity_type: str = Field(default="concept", max_length=50)
    description: str = Field(default="", max_length=2000)


class RelationshipCreate(BaseModel):
    subject: str = Field(min_length=2, max_length=200)
    relation: str = Field(min_length=2, max_length=80)
    object: str = Field(min_length=2, max_length=200)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    note: str = Field(default="", max_length=500)


class MergeRequest(BaseModel):
    into_entity_id: uuid.UUID


class BuildRequest(BaseModel):
    document_ids: list[uuid.UUID] | None = None
    include_memories: bool = True


@router.get("")
async def graph_overview(
    q: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await get_graph_snapshot(db, user.id, q=q, limit=limit)


@router.post("/build")
async def build_graph(
    payload: BuildRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    payload = payload or BuildRequest()
    if payload.document_ids:
        owned = (await db.execute(
            select(Document.id).where(
                Document.id.in_(payload.document_ids),
                Document.user_id == user.id,
                Document.deleted_at.is_(None),
            )
        )).scalars().all()
        if len(owned) != len(set(payload.document_ids)):
            raise HTTPException(status_code=404, detail="One or more documents not found")
    return await build_graph_from_sources(
        db, user.id, document_ids=payload.document_ids, include_memories=payload.include_memories
    )


@router.get("/context")
async def graph_context(
    q: str = Query(min_length=2, max_length=1000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.services.graph_service import graph_context_for_query

    return {"facts": await graph_context_for_query(db, user.id, q)}


@router.post("/entities", status_code=201)
async def create_entity(
    payload: EntityCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        entity = await get_or_create_entity(
            db, user.id, payload.name, entity_type=payload.entity_type, description=payload.description
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    return {"id": str(entity.id), "name": entity.name, "canonical_name": entity.canonical_name,
            "entity_type": entity.entity_type, "description": entity.description}


@router.post("/relationships", status_code=201)
async def create_relationship(
    payload: RelationshipCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        edge, created = await add_relationship(
            db, user.id, payload.subject, payload.relation, payload.object,
            confidence=payload.confidence, source_type="manual", snippet=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    return {"id": str(edge.id), "created": created, "relation": edge.relation,
            "confidence": edge.confidence}


@router.post("/entities/{entity_id}/merge")
async def merge_entity(
    entity_id: uuid.UUID,
    payload: MergeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await merge_entities(db, user.id, entity_id, payload.into_entity_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return result


@router.delete("/relationships/{relationship_id}", status_code=204)
async def deactivate_relationship(
    relationship_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ok = await delete_relationship_soft(db, user.id, relationship_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Relationship not found")
    await db.commit()
    return None


@router.get("/entities/{entity_id}/neighbors")
async def entity_neighbors(
    entity_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(
        select(GraphEntity).where(
            GraphEntity.id == entity_id,
            GraphEntity.user_id == user.id,
            GraphEntity.merged_into_id.is_(None),
        )
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    snapshot = await get_graph_snapshot(db, user.id, limit=500)
    edges = [
        e for e in snapshot["relationships"]
        if e["source_entity_id"] == str(entity_id) or e["target_entity_id"] == str(entity_id)
    ]
    neighbors = []
    for e in edges:
        other_id = e["target_entity_id"] if e["source_entity_id"] == str(entity_id) else e["source_entity_id"]
        ent = next((x for x in snapshot["entities"] if x["id"] == other_id), None)
        if ent:
            neighbors.append({"entity": ent, "relationship": e})
    return {"entity": {"id": str(row.id), "name": row.name}, "neighbors": neighbors}
