import uuid
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import app.db.base as db_base
from app.core.config import settings
from app.core.deps import get_current_user, rate_limit
from app.db.base import get_db
from app.models import Conversation, Message, User
from app.services.chat_service import _sse, get_user_conversation, stream_rag_chat
from app.services.llm_service import llm_service

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatStreamRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    conversation_id: str | None = None
    document_ids: list[str] | None = None
    provider: str | None = None  # 'gemini' or 'groq' preference

    @field_validator("message")
    @classmethod
    def reject_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message must not be blank")
        return value


SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@router.get("/providers")
async def chat_providers(user: User = Depends(rate_limit("chat_info"))):
    return {
        "configured_providers": llm_service.available_providers(),
        "primary": settings.llm_provider,
        "gemini_model": settings.gemini_model,
        "groq_model": settings.groq_model,
        "embedding_provider": settings.embedding_provider,
    }


@router.post("/stream", dependencies=[Depends(rate_limit("chat_stream", 30, 60))])
async def chat_stream(
    payload: ChatStreamRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if payload.conversation_id:
        try:
            conv_id = uuid.UUID(payload.conversation_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid conversation_id") from exc
        conv = await get_user_conversation(db, user.id, conv_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
    else:
        conv = Conversation(
            user_id=user.id,
            title=payload.message.strip()[:80] or "New chat",
            selected_document_ids=[],
        )
        db.add(conv)
        await db.commit()
        await db.refresh(conv)

    doc_ids = payload.document_ids if payload.document_ids is not None else conv.selected_document_ids or None
    user_id, conv_id = user.id, conv.id
    await db.commit()

    async def _stream() -> AsyncGenerator[str, None]:
        # FastAPI closes request-scoped dependencies before a StreamingResponse's
        # body iterator runs. Use a dedicated session so conversation mutations
        # inside stream_rag_chat (selected docs, title, summary) are persisted.
        async with db_base.AsyncSessionLocal() as stream_db:
            stream_user = await stream_db.get(User, user_id)
            stream_conv = await get_user_conversation(stream_db, user_id, conv_id)
            if stream_user is None or stream_conv is None:
                yield _sse("error", {"message": "Conversation is no longer available"})
                return
            async for chunk in stream_rag_chat(
                stream_db, stream_user, stream_conv, payload.message, doc_ids, payload.provider
            ):
                yield chunk

    return StreamingResponse(_stream(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/regenerate", dependencies=[Depends(rate_limit("chat_regen", 30, 60))])
async def regenerate_last(
    payload: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conv_id_str = str(payload.get("conversation_id", ""))
    try:
        conv_id = uuid.UUID(conv_id_str)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid conversation_id") from exc
    conv = await get_user_conversation(db, user.id, conv_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    msgs = (
        (
            await db.execute(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    last_user = next((m for m in reversed(msgs) if m.role == "user"), None)
    if last_user is None:
        raise HTTPException(status_code=400, detail="No user message to regenerate from")

    # Remove trailing assistant message(s) after the last user message
    after_last_user = False
    to_delete: list[str] = []
    for m in msgs:
        if m.id == last_user.id:
            after_last_user = True
            continue
        if after_last_user and m.role == "assistant":
            to_delete.append(m.id)
    if to_delete:
        await db.execute(delete(Message).where(Message.id.in_(to_delete)))
        await db.commit()

    user_id, conv_id, question, message_id = user.id, conv.id, last_user.content, last_user.id
    await db.commit()

    async def _stream() -> AsyncGenerator[str, None]:
        async with db_base.AsyncSessionLocal() as stream_db:
            stream_user = await stream_db.get(User, user_id)
            stream_conv = await get_user_conversation(stream_db, user_id, conv_id)
            if stream_user is None or stream_conv is None:
                yield _sse("error", {"message": "Conversation is no longer available"})
                return
            async for chunk in stream_rag_chat(
                stream_db,
                stream_user,
                stream_conv,
                question,
                stream_conv.selected_document_ids or None,
                save_user_message=False,
                current_message_id=message_id,
            ):
                yield chunk

    return StreamingResponse(_stream(), media_type="text/event-stream", headers=SSE_HEADERS)
