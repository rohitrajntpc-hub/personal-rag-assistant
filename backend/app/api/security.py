"""User-facing security, privacy, audit and provider observability endpoints."""

from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.observability import audit, get_request_ip, provider_health, screen_untrusted_text
from app.db.base import get_db
from app.models import (
    ActionItem,
    AgentExecution,
    AnswerVerification,
    AuditLog,
    Briefing,
    Collection,
    Conversation,
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentComparison,
    Embedding,
    GraphEntity,
    GraphRelationship,
    GraphRelationshipSource,
    Memory,
    Message,
    ResearchReport,
    StudyDeck,
    UsageLog,
    User,
    UserProfile,
    VoiceSession,
)

router = APIRouter(prefix="/security", tags=["security"])


class ScreenRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


def _iso(value):
    return value.isoformat() if value is not None else None


@router.get("/audit")
async def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(AuditLog).where(AuditLog.user_id == user.id)
            .order_by(AuditLog.created_at.desc()).limit(limit)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id), "action": r.action, "resource_type": r.resource_type,
            "resource_id": r.resource_id, "metadata": r.metadata_,
            "ip_address": r.ip_address, "created_at": _iso(r.created_at),
        }
        for r in rows
    ]


@router.get("/provider-health")
async def get_provider_health(
    days: int = Query(default=7, ge=1, le=90),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.services.llm_service import llm_service

    health = await provider_health(db, user_id=user.id, days=days)
    health["availability"] = {
        provider: llm_service.provider_status(provider) for provider in ("groq", "gemini")
    }
    backup = llm_service.groq_backup_model
    if backup and backup != settings.groq_model:
        health["availability"]["groq"]["backup"] = {"model": backup, **llm_service.provider_status("groq", backup)}
    health["configured"] = {
        "llm": llm_service.is_configured(),
        "stt_provider": settings.voice_stt_provider,
        "tts_provider": settings.voice_tts_provider,
        "vision_provider": settings.vision_provider,
        "ocr_provider": settings.ocr_provider,
    }
    return health


@router.post("/screen")
async def screen_text(payload: ScreenRequest, user: User = Depends(get_current_user)):
    result = screen_untrusted_text(payload.text)
    return {
        "suspicious": result.suspicious,
        "matched_patterns": result.matched_patterns,
        "sanitized_text": result.sanitized_text,
    }


@router.get("/export")
async def export_user_data(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Export all personal data owned by the authenticated user (GDPR-style portability)."""
    async def rows(model, *conditions):
        stmt = select(model).where(model.user_id == user.id, *conditions)
        return (await db.execute(stmt)).scalars().all()

    def dump(items, exclude: set[str] | None = None):
        skip = exclude or set()
        return [
            {k: _iso(v) if hasattr(v, "isoformat") else (str(v) if k == "id" else v)
             for k, v in vars(item).items() if not k.startswith("_") and k not in skip}
            for item in items
        ]

    profile = (await db.execute(select(UserProfile).where(UserProfile.user_id == user.id))).scalar_one_or_none()
    data = {
        "account": {"id": str(user.id), "email": user.email, "is_active": user.is_active,
                    "is_verified": user.is_verified, "created_at": _iso(user.created_at),
                    "locale": profile.locale if profile else "en",
                    "display_name": profile.display_name if profile else ""},
        "collections": dump(await rows(Collection)),
        "documents": dump(await rows(Document)),
        "document_chunks": dump(await rows(DocumentChunk)),
        "document_assets": dump(await rows(DocumentAsset)),
        "conversations": dump(await rows(Conversation)),
        "messages": dump(await rows(Message)),
        "memories": dump(await rows(Memory)),
        "verifications": dump(await rows(AnswerVerification)),
        "graph_entities": dump(await rows(GraphEntity)),
        "graph_relationships": dump(await rows(GraphRelationship)),
        "graph_relationship_sources": dump(await rows(GraphRelationshipSource)),
        "research_reports": dump(await rows(ResearchReport)),
        "study_decks": dump(await rows(StudyDeck)),
        "action_items": dump(await rows(ActionItem)),
        "briefings": dump(await rows(Briefing)),
        "document_comparisons": dump(await rows(DocumentComparison)),
        "voice_sessions": dump(await rows(VoiceSession)),
        "agent_executions": dump(await rows(AgentExecution)),
        "usage_logs": dump(await rows(UsageLog)),
        "audit_logs": dump(await rows(AuditLog)),
    }
    await audit(db, "security.export", user_id=user.id, resource_type="account", resource_id=str(user.id))
    await db.commit()
    return data


@router.delete("/derived-data")
async def purge_derived_data(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Securely purge derived indexes, graph, assets and cached files; keep source documents."""
    owned_docs = (
        await db.execute(select(Document.id).where(Document.user_id == user.id))
    ).scalars().all()
    assets = (
        await db.execute(select(DocumentAsset).where(DocumentAsset.user_id == user.id))
    ).scalars().all()
    for asset in assets:
        path = asset.storage_path
        if path:
            try:
                candidate = Path(path)
                base = Path(settings.upload_dir).resolve()
                if candidate.resolve().is_relative_to(base) and candidate.is_file():
                    candidate.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    if owned_docs:
        await db.execute(delete(Embedding).where(Embedding.user_id == user.id))
        await db.execute(delete(DocumentChunk).where(DocumentChunk.user_id == user.id))
        await db.execute(delete(DocumentAsset).where(DocumentAsset.user_id == user.id))
        for doc in (
            await db.execute(select(Document).where(Document.id.in_(owned_docs)))
        ).scalars().all():
            doc.status = "queued"
            doc.page_count = 0
            doc.error_message = None

    await db.execute(delete(GraphRelationshipSource).where(GraphRelationshipSource.user_id == user.id))
    await db.execute(delete(GraphRelationship).where(GraphRelationship.user_id == user.id))
    await db.execute(delete(GraphEntity).where(GraphEntity.user_id == user.id))
    await db.execute(delete(AnswerVerification).where(AnswerVerification.user_id == user.id))
    await db.execute(delete(VoiceSession).where(VoiceSession.user_id == user.id))
    await audit(db, "security.purge_derived", user_id=user.id, resource_type="account",
                resource_id=str(user.id), ip_address=get_request_ip(request))
    await db.commit()
    return {"purged": True, "documents_requeued": len(owned_docs), "assets_removed": len(assets)}
