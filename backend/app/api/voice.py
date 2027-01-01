import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.observability import audit
from app.db.base import get_db
from app.models import User, VoiceSession
from app.services.chat_service import build_citations_and_context
from app.services.llm_service import LLMError, llm_service
from app.services.retrieval_service import search_chunks

router = APIRouter(prefix="/voice", tags=["voice"])


class VoiceCommandRequest(BaseModel):
    transcript: str = Field(min_length=1, max_length=2000)
    language: str = Field(default="auto", pattern="^(auto|en|hi)$")
    session_id: uuid.UUID | None = None
    mode: str = Field(default="chat", pattern="^(chat|command)$")


class VoiceRespondRequest(BaseModel):
    session_id: uuid.UUID | None = None
    transcript: str = Field(min_length=1, max_length=2000)
    language: str = Field(default="auto", pattern="^(auto|en|hi)$")
    document_ids: list[str] = Field(default_factory=list)


def _detect_language(text: str, requested: str) -> str:
    if requested in {"en", "hi"}:
        return requested
    return "hi" if any("\u0900" <= ch <= "\u097F" for ch in text) else "en"


def _command_reply(text: str, lang: str) -> tuple[str, str]:
    t = text.lower()
    if any(k in t for k in ["open search", "search", "खोज", "सर्च"]):
        return "navigate", "/search" if lang == "en" else "खोज पेज खोल रहा हूँ।"
    if any(k in t for k in ["open memory", "memory", "मेमोरी"]):
        return "navigate", "/memory"
    if any(k in t for k in ["open documents", "library", "दस्तावेज", "लाइब्रेरी"]):
        return "navigate", "/documents"
    if any(k in t for k in ["daily briefing", "briefing", "ब्रीफिंग"]):
        return "navigate", "/briefing"
    if any(k in t for k in ["knowledge graph", "graph", "ग्राफ"]):
        return "navigate", "/graph"
    return "chat", ""


@router.get("/config")
async def voice_config(user: User = Depends(get_current_user)):
    return {
        "enabled": settings.voice_enabled,
        "stt_provider": settings.voice_stt_provider,
        "tts_provider": settings.voice_tts_provider,
        "privacy": "ephemeral",
        "audio_stored": False,
        "max_transcript_chars": settings.voice_max_transcript_chars,
        "languages": ["en", "hi", "auto"],
    }


@router.post("/command")
async def voice_command(payload: VoiceCommandRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not settings.voice_enabled:
        raise HTTPException(status_code=403, detail="Voice assistant is disabled")
    transcript = payload.transcript.strip()[: settings.voice_max_transcript_chars]
    lang = _detect_language(transcript, payload.language)
    action, target = _command_reply(transcript, lang)
    session = None
    if payload.session_id:
        session = (await db.execute(select(VoiceSession).where(VoiceSession.id == payload.session_id, VoiceSession.user_id == user.id))).scalar_one_or_none()
    if session is None:
        session = VoiceSession(user_id=user.id, language=lang, mode=payload.mode, privacy="ephemeral", transcript=[])
        db.add(session)
        await db.flush()
    turns = list(session.transcript or [])
    turns.append({"role": "user", "text": transcript, "at": datetime.now(UTC).isoformat()})
    if action == "navigate":
        reply = f"Opening {target}." if lang == "en" else f"{target} खोल रहा हूँ।"
    else:
        reply = ""
    turns.append({"role": "assistant", "text": reply, "action": action, "target": target, "at": datetime.now(UTC).isoformat()})
    session.transcript = turns[-20:]
    session.language = lang
    await audit(db, "voice.command", user_id=user.id, resource_type="voice_session", resource_id=str(session.id), metadata={"action": action})
    await db.commit()
    return {"session_id": str(session.id), "language": lang, "action": action, "target": target, "reply": reply, "privacy": "ephemeral"}


@router.post("/respond")
async def voice_respond(payload: VoiceRespondRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not settings.voice_enabled:
        raise HTTPException(status_code=403, detail="Voice assistant is disabled")
    transcript = payload.transcript.strip()[: settings.voice_max_transcript_chars]
    lang = _detect_language(transcript, payload.language)
    retrieved = await search_chunks(db, user.id, transcript, mode="hybrid", top_k=4, document_ids=payload.document_ids or None)
    context_text, citations = build_citations_and_context(retrieved)
    if llm_service.is_configured():
        try:
            res = await llm_service.complete(
                f"Answer the user's voice question clearly and briefly. Use citations like [1] when using document context.\n\nQuestion: {transcript}\n\nContext:\n{context_text or 'No relevant document context.'}",
                system="You are a voice assistant for a personal knowledge platform. Be factual, concise, and safe.",
                max_tokens=350,
                timeout_override=20.0,
            )
            answer = res.text
            model = f"{res.provider}:{res.model}"
        except LLMError:
            answer = (retrieved[0].text[:500] if retrieved else ("I could not find that in your documents." if lang == "en" else "मुझे यह आपके दस्तावेज़ों में नहीं मिला।"))
            model = "retrieval-only"
    else:
        answer = (f"From your documents: {' '.join(retrieved[0].text.split())[:450]}" if retrieved else ("I could not find that in your documents." if lang == "en" else "मुझे यह आपके दस्तावेज़ों में नहीं मिला।"))
        model = "retrieval-only"

    session = None
    if payload.session_id:
        session = (await db.execute(select(VoiceSession).where(VoiceSession.id == payload.session_id, VoiceSession.user_id == user.id))).scalar_one_or_none()
    if session is None:
        session = VoiceSession(user_id=user.id, language=lang, mode="chat", privacy="ephemeral", transcript=[])
        db.add(session)
        await db.flush()
    turns = list(session.transcript or [])
    turns.append({"role": "user", "text": transcript, "at": datetime.now(UTC).isoformat()})
    turns.append({"role": "assistant", "text": answer, "citations": citations, "at": datetime.now(UTC).isoformat()})
    session.transcript = turns[-20:]
    session.language = lang
    await db.commit()
    return {"session_id": str(session.id), "language": lang, "answer": answer, "citations": citations, "model": model, "privacy": "ephemeral", "audio_stored": False}


@router.get("/sessions")
async def list_voice_sessions(limit: int = Query(default=20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(VoiceSession).where(VoiceSession.user_id == user.id).order_by(VoiceSession.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(r.id), "language": r.language, "mode": r.mode, "privacy": r.privacy, "turn_count": len(r.transcript or []), "created_at": r.created_at.isoformat()} for r in rows]
