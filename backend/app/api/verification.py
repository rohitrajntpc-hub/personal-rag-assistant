import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import AnswerVerification, Conversation, Message, User
from app.services.verification_service import verification_out, verify_against_documents

router = APIRouter(prefix="/verification", tags=["verification"])


class VerificationCheckRequest(BaseModel):
    question: str = Field(default="", max_length=2000)
    answer: str = Field(min_length=5, max_length=12000)
    document_ids: list[str] | None = None


@router.post("/check")
async def check_claim(
    payload: VerificationCheckRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Verify an arbitrary answer against the user's documents without storing a message."""
    report = await verify_against_documents(
        db, user.id, payload.question or payload.answer, payload.answer, payload.document_ids
    )
    return report.to_dict()


@router.get("")
async def list_verifications(
    conversation_id: uuid.UUID | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AnswerVerification).where(AnswerVerification.user_id == user.id)
    if conversation_id is not None:
        conv = await db.execute(
            select(Conversation.id).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user.id,
                Conversation.deleted_at.is_(None),
            )
        )
        if conv.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        stmt = stmt.join(Message, Message.id == AnswerVerification.message_id).where(
            Message.conversation_id == conversation_id
        )
    rows = (await db.execute(stmt.order_by(AnswerVerification.created_at.desc()).limit(limit))).scalars().all()
    return [verification_out(r) for r in rows]


@router.get("/{message_id}")
async def get_verification(
    message_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    msg = await db.execute(
        select(Message.id).where(Message.id == message_id, Message.user_id == user.id)
    )
    if msg.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Message not found")
    row = (await db.execute(
        select(AnswerVerification).where(
            AnswerVerification.message_id == message_id, AnswerVerification.user_id == user.id
        )
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="No verification stored for this message")
    return verification_out(row)
