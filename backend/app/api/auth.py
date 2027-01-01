import asyncio
import logging
import smtplib
import uuid
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.deps import ip_rate_limit
from app.core.security import (
    create_token,
    decode_token,
    generate_opaque_token,
    hash_password_async,
    hash_token,
    verify_password_async,
)
from app.db.base import get_db
from app.models import PasswordResetToken, RefreshToken, User, UserProfile
from app.schemas.auth import (
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    RefreshRequest,
    ResetPasswordRequest,
    TokenPair,
    UserLogin,
    UserOut,
    UserRegister,
)

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)


def _send_reset_email(to_email: str, token: str) -> None:
    """Send a password-reset link using the operator's SMTP server."""
    link = f"{settings.app_base_url.rstrip('/')}/reset-password?token={token}"
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to_email
    message["Subject"] = "Reset your Personal AI RAG Assistant password"
    message.set_content(
        f"Hello,\n\nUse the link below to reset your password. It expires in 30 minutes.\n\n"
        f"{link}\n\nIf you did not request this, you can ignore this email.\n"
    )
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
        if settings.smtp_use_tls:
            smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(message)


async def _issue_token_pair(db: AsyncSession, user: User, user_agent: str = "") -> TokenPair:
    family_id = str(uuid.uuid4())
    refresh_token = create_token(str(user.id), "refresh")
    expires_at = datetime.now(UTC) + timedelta(days=settings.refresh_token_expire_days)
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(refresh_token),
            expires_at=expires_at,
            family_id=family_id,
            user_agent=user_agent[:300],
        )
    )
    access_token = create_token(str(user.id), "access")
    await db.commit()
    # Reload user with profile for response
    result = await db.execute(
        select(User).where(User.id == user.id).options(selectinload(User.profile))
    )
    fresh_user = result.scalar_one()
    return TokenPair(access_token=access_token, refresh_token=refresh_token, user=UserOut.model_validate(fresh_user))


@router.post("/register", response_model=TokenPair, status_code=status.HTTP_201_CREATED, dependencies=[Depends(ip_rate_limit("register", 10, 60))])
async def register(payload: UserRegister, request: Request, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == payload.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")
    user = User(
        email=payload.email,
        password_hash=await hash_password_async(payload.password),
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(
        UserProfile(
            user_id=user.id,
            display_name=payload.display_name or payload.email.split("@")[0],
            locale=payload.locale or "en",
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists") from None
    return await _issue_token_pair(db, user, request.headers.get("user-agent", ""))


@router.post("/login", response_model=TokenPair, dependencies=[Depends(ip_rate_limit("login", 20, 60))])
async def login(payload: UserLogin, request: Request, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(User).where(User.email == payload.email, User.deleted_at.is_(None))
    )
    user = result.scalar_one_or_none()
    if user is None or not user.is_active or not await verify_password_async(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    return await _issue_token_pair(db, user, request.headers.get("user-agent", ""))


@router.post("/refresh", response_model=TokenPair)
async def refresh(payload: RefreshRequest, request: Request, db: AsyncSession = Depends(get_db)):
    try:
        decode_token(payload.refresh_token, expected_type="refresh")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token") from exc

    token_hash = hash_token(payload.refresh_token)
    now = datetime.now(UTC)
    # Atomic claim: only one concurrent refresh can rotate a given token.
    claimed = await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        )
        .values(revoked_at=now)
        .returning(RefreshToken.user_id, RefreshToken.family_id)
    )
    row = claimed.first()
    if row is None:
        # Token already revoked or expired — reject without revoking the whole family.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token revoked or expired")

    user_id = row.user_id
    family_id = row.family_id

    user_result = await db.execute(
        select(User)
        .where(User.id == user_id, User.deleted_at.is_(None), User.is_active.is_(True))
        .options(selectinload(User.profile))
    )
    user = user_result.scalar_one_or_none()
    if user is None:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not active")

    new_refresh = create_token(str(user.id), "refresh")
    new_family_id = family_id  # Preserve family across rotation
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(new_refresh),
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
            family_id=new_family_id,
            user_agent=request.headers.get("user-agent", "")[:300],
        )
    )
    access_token = create_token(str(user.id), "access")
    await db.commit()
    return TokenPair(access_token=access_token, refresh_token=new_refresh, user=UserOut.model_validate(user))


@router.post("/logout")
async def logout(payload: RefreshRequest | None = None, db: AsyncSession = Depends(get_db)):
    if payload and payload.refresh_token:
        token_hash = hash_token(payload.refresh_token)
        result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
        stored = result.scalar_one_or_none()
        if stored and stored.revoked_at is None:
            stored.revoked_at = datetime.now(UTC)
            await db.commit()
    return {"message": "Logged out"}


@router.post("/forgot-password", response_model=ForgotPasswordResponse, dependencies=[Depends(ip_rate_limit("forgot", 10, 60))])
async def forgot_password(payload: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)):
    is_prod = settings.environment.lower() == "production"
    if is_prod and not settings.smtp_configured:
        # Never pretend an email was sent when no mail server is configured.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Password reset email delivery is not configured on this server. Please contact the administrator.",
        )

    result = await db.execute(
        select(User).where(User.email == payload.email.lower(), User.deleted_at.is_(None))
    )
    user = result.scalar_one_or_none()
    debug_token = None
    if user is not None:
        token = generate_opaque_token()
        db.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=datetime.now(UTC) + timedelta(minutes=30),
            )
        )
        await db.commit()
        if is_prod:
            try:
                await asyncio.to_thread(_send_reset_email, user.email, token)
            except Exception:  # noqa: BLE001
                logger.exception("Failed to send password reset email to %s", user.email)
                # Do not leave an undelivered live token in the database.
                await db.execute(
                    update(PasswordResetToken)
                    .where(PasswordResetToken.token_hash == hash_token(token), PasswordResetToken.used_at.is_(None))
                    .values(used_at=datetime.now(UTC))
                )
                await db.commit()
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Could not send the password reset email right now. Please try again later.",
                ) from None
        elif settings.allow_debug_reset_token:
            # Explicitly enabled local dev flow: no SMTP required, return the token directly.
            debug_token = token
    return ForgotPasswordResponse(
        message="If an account with that email exists, password reset instructions have been generated.",
        debug_token=debug_token,
    )


@router.post("/reset-password")
async def reset_password(payload: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    token_hash = hash_token(payload.token)
    now = datetime.now(UTC)
    # Atomic single-use claim prevents concurrent resets with the same token.
    claimed = await db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
        .values(used_at=now)
        .returning(PasswordResetToken.user_id)
    )
    row = claimed.first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token")

    user_result = await db.execute(select(User).where(User.id == row.user_id, User.deleted_at.is_(None)))
    user = user_result.scalar_one_or_none()
    if user is None:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")

    user.password_hash = await hash_password_async(payload.new_password)
    user.password_changed_at = datetime.now(UTC)
    # Invalidate every other outstanding reset token and all active sessions.
    await db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))
    await db.commit()
    return {"message": "Password reset successful. Please log in with your new password."}
