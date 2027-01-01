import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import Collection, CollectionDocument, Document, User
from app.schemas.documents import CollectionCreate, CollectionOut, CollectionUpdate

router = APIRouter(prefix="/collections", tags=["collections"])


@router.get("", response_model=list[CollectionOut])
async def list_collections(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Collection)
        .where(Collection.user_id == user.id, Collection.deleted_at.is_(None))
        .order_by(Collection.name.asc())
    )
    cols = list(result.scalars().all())
    out: list[CollectionOut] = []
    for c in cols:
        cnt = (
            await db.execute(
                select(func.count(func.distinct(Document.id)))
                .where(
                    Document.deleted_at.is_(None),
                    or_(
                        Document.collection_id == c.id,
                        Document.id.in_(
                            select(CollectionDocument.document_id).where(
                                CollectionDocument.collection_id == c.id
                            )
                        ),
                    )
                )
            )
        ).scalar_one()
        out.append(
            CollectionOut(
                id=c.id,
                name=c.name,
                description=c.description,
                created_at=c.created_at,
                document_count=cnt,
            )
        )
    return out


@router.post("", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(
    payload: CollectionCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    existing = await db.execute(
        select(Collection).where(
            Collection.user_id == user.id,
            func.lower(Collection.name) == payload.name.strip().lower(),
            Collection.deleted_at.is_(None),
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="A collection with this name already exists")
    col = Collection(user_id=user.id, name=payload.name.strip(), description=payload.description.strip())
    db.add(col)
    await db.commit()
    await db.refresh(col)
    return CollectionOut(
        id=col.id, name=col.name, description=col.description, created_at=col.created_at, document_count=0
    )


@router.patch("/{collection_id}", response_model=CollectionOut)
async def update_collection(
    collection_id: uuid.UUID,
    payload: CollectionUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Collection).where(
            Collection.id == collection_id, Collection.user_id == user.id, Collection.deleted_at.is_(None)
        )
    )
    col = result.scalar_one_or_none()
    if col is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    if payload.name is not None:
        col.name = payload.name.strip()
    if payload.description is not None:
        col.description = payload.description
    await db.commit()
    return CollectionOut(id=col.id, name=col.name, description=col.description, created_at=col.created_at)


@router.delete("/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(
    collection_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Collection).where(
            Collection.id == collection_id, Collection.user_id == user.id, Collection.deleted_at.is_(None)
        )
    )
    col = result.scalar_one_or_none()
    if col is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    # Never delete user documents when a collection is removed - just ungroup them
    await db.execute(
        update(Document).where(Document.collection_id == collection_id).values(collection_id=None)
    )
    await db.execute(delete(CollectionDocument).where(CollectionDocument.collection_id == collection_id))
    col.deleted_at = datetime.now(UTC)
    await db.commit()
    return None
