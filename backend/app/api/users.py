from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.deps import get_current_user
from app.core.security import hash_password_async, verify_password_async
from app.db.base import get_db
from app.models import Document, PasswordResetToken, RefreshToken, User, UserProfile
from app.schemas.auth import (
    AccountDeleteRequest,
    PasswordChangeRequest,
    ProfileUpdate,
    UserOut,
)

router = APIRouter(prefix="/users", tags=["users"])


async def _load_user(db: AsyncSession, user_id) -> User:
    result = await db.execute(
        select(User).where(User.id == user_id).options(selectinload(User.profile))
    )
    return result.scalar_one()


@router.get("/me", response_model=UserOut)
async def get_me(user: User = Depends(get_current_user)):
    return user


@router.patch("/me/profile", response_model=UserOut)
async def update_profile(
    payload: ProfileUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(UserProfile).where(UserProfile.user_id == user.id))
    profile = result.scalar_one_or_none()
    if profile is None:
        profile = UserProfile(user_id=user.id)
        db.add(profile)
    if payload.display_name is not None:
        profile.display_name = payload.display_name
    if payload.locale is not None:
        profile.locale = payload.locale
    if payload.bio is not None:
        profile.bio = payload.bio
    if payload.preferences is not None:
        merged = dict(profile.preferences or {})
        merged.update(payload.preferences)
        profile.preferences = merged
    await db.commit()
    return await _load_user(db, user.id)


@router.post("/me/change-password")
async def change_password(
    payload: PasswordChangeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    fresh = await _load_user(db, user.id)
    if not await verify_password_async(payload.current_password, fresh.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    fresh.password_hash = await hash_password_async(payload.new_password)
    now = datetime.now(UTC)
    fresh.password_changed_at = now
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    await db.commit()
    return {"message": "Password updated. Other sessions have been signed out."}


@router.delete("/me", status_code=status.HTTP_200_OK)
async def delete_account(
    payload: AccountDeleteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    fresh = await _load_user(db, user.id)
    if not await verify_password_async(payload.password, fresh.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password confirmation failed")
    now = datetime.now(UTC)
    # Soft delete user and documents (recoverable; never silently hard-deleted)
    fresh.is_active = False
    fresh.deleted_at = now
    fresh.email = f"deleted+{user.id}@invalid.local"
    if fresh.profile is not None:
        fresh.profile.display_name = ""
        fresh.profile.bio = ""
    await db.execute(
        update(Document).where(Document.user_id == user.id).values(deleted_at=now, status="deleted")
    )
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    await db.commit()
    return {"message": "Account deactivated and data marked for deletion."}
