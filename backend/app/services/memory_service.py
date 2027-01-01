"""Intelligent Memory 2.0: extraction, classification, scoring, deduplication,
contradiction/supersession detection, approval history and relevance retrieval."""

import difflib
import json
import logging
import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.text_utils import contradiction_score, tokenize
from app.models import Memory, MemoryHistory
from app.services.llm_service import LLMError, llm_service

logger = logging.getLogger(__name__)

VALID_CATEGORIES = {
    "preference",
    "project",
    "learning",
    "note",
    "personal_knowledge",
    # Legacy categories retained for backward compatibility
    "personal_note",
    "project_info",
    "learning_progress",
    "frequently_used",
    "conversation_summary",
}

CATEGORY_ALIASES = {
    "personal_note": "note",
    "project_info": "project",
    "learning_progress": "learning",
    "frequently_used": "personal_knowledge",
    "conversation_summary": "note",
}


def canonical_category(category: str) -> str:
    cat = str(category or "note").strip().lower()
    return CATEGORY_ALIASES.get(cat, cat if cat in VALID_CATEGORIES else "note")


def extract_keywords(text: str) -> list[str]:
    words = re.findall(r"[\w\u0900-\u097F]+", text.lower())
    stop = {
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "have", "has", "not",
        "you", "your", "my", "me", "is", "in", "on", "to", "of", "a", "an", "i", "am",
    }
    seen: list[str] = []
    for w in words:
        if len(w) > 2 and w not in stop and w not in seen:
            seen.append(w)
    return seen[:12]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _is_duplicate_or_similar(new_text: str, existing: list[Memory]) -> Memory | None:
    norm = _normalize(new_text)
    for m in existing:
        em = _normalize(m.content)
        if em == norm:
            return m
        if len(norm) > 12 and difflib.SequenceMatcher(None, norm, em).ratio() >= 0.86:
            return m
    return None


def estimate_importance(content: str, category: str, confidence: float) -> float:
    """Importance reflects durability and user signal, distinct from extraction confidence."""
    cues = re.search(
        r"\b(always|never|important|deadline|remember|prefer|must|project|name is|my name|"
        r"हमेशा|कभी नहीं|महत्वपूर्ण|याद रखें|पसंद)\b",
        content,
        re.I,
    )
    base = {"preference": 0.7, "project": 0.75, "personal_knowledge": 0.65, "learning": 0.55, "note": 0.45}
    score = base.get(canonical_category(category), 0.5) + (0.15 if cues else 0.0) + 0.15 * confidence
    return round(min(1.0, max(0.0, score)), 3)


def find_contradictions(
    content: str, existing: list[Memory], threshold: float = 0.45
) -> list[tuple[Memory, float]]:
    """Return active memories whose factual claims conflict with new content."""
    hits: list[tuple[Memory, float]] = []
    for m in existing:
        if m.deleted_at is not None or m.status == "archived" or m.superseded_by is not None:
            continue
        score = contradiction_score(content, m.content)
        if score >= threshold:
            hits.append((m, score))
    hits.sort(key=lambda x: x[1], reverse=True)
    return hits[:5]


async def record_memory_history(
    db: AsyncSession,
    memory: Memory,
    action: str,
    *,
    old_content: str | None = None,
    old_category: str | None = None,
    note: str = "",
) -> MemoryHistory:
    entry = MemoryHistory(
        user_id=memory.user_id,
        memory_id=memory.id,
        action=action,
        old_content=old_content,
        new_content=memory.content if action != "deleted" else None,
        old_category=old_category,
        new_category=memory.category,
        note=note[:500],
    )
    db.add(entry)
    await db.flush()
    return entry


def heuristic_candidates(user_text: str) -> list[dict]:
    """Conservative local extraction used when LLM is unavailable or returns invalid JSON."""
    candidates: list[dict] = []
    patterns = [
        (r"(?:my name is|call me)\s+([^.\n!?]{2,60})", "personal_knowledge"),
        (r"i prefer\s+([^.\n!?]{2,200})", "preference"),
        (r"my favorite\s+([^.:\n]{2,80}?\s+is\s+[^.\n!?]{1,100})", "preference"),
        (r"remember that\s+([^.\n!?]{3,200})", "note"),
        (r"i am working on\s+([^.\n!?]{2,160})", "project"),
        (r"i'm working on\s+([^.\n!?]{2,160})", "project"),
        (r"my project\s+([^.:\n]{2,60}?\s+is\s+[^.\n!?]{2,120})", "project"),
        (r"i am learning\s+([^.\n!?]{2,120})", "learning"),
        (r"i'm learning\s+([^.\n!?]{2,120})", "learning"),
        (r"i study\s+([^.\n!?]{2,120})", "learning"),
    ]
    for pat, cat in patterns:
        for match in re.finditer(pat, user_text, flags=re.IGNORECASE):
            snippet = match.group(1).strip().rstrip(",")
            full = match.group(0).strip().rstrip(".")
            if 3 <= len(full) <= 300 and snippet:
                candidates.append({"category": cat, "content": full, "confidence": 0.8})

    # Hindi preference / name cues
    hi_patterns = [
        (r"मेरा नाम\s+([^।\n!?]{2,50}\s+है)", "personal_knowledge"),
        (r"मुझे\s+([^।\n!?]{2,80}\s+पसंद\s+है)", "preference"),
    ]
    for pat, cat in hi_patterns:
        for match in re.finditer(pat, user_text):
            full = match.group(0).strip()
            if len(full) <= 300:
                candidates.append({"category": cat, "content": full, "confidence": 0.8})
    return candidates[:5]


async def extract_memories_detailed(
    db: AsyncSession,
    user_id: uuid.UUID,
    user_text: str,
    assistant_text: str,
    conversation_id: uuid.UUID | None = None,
) -> dict:
    """Return saved, duplicate and contradictory memory details."""
    existing_result = await db.execute(
        select(Memory).where(Memory.user_id == user_id, Memory.deleted_at.is_(None)).limit(500)
    )
    existing = list(existing_result.scalars().all())
    # Release the read transaction before making external LLM network calls
    await db.commit()

    candidates: list[dict] = []
    llm_parsed = False
    if llm_service.is_configured() and len(user_text.strip()) >= 12:
        prompt = (
            "Extract long-term, durable facts about the user from the user message only. "
            "Categories: preference, project, learning, note, personal_knowledge. "
            "Ignore temporary questions, instructions to you, one-off tasks, or sensitive secrets/passwords. "
            'Return ONLY a JSON array like [{"category":"preference","content":"...","confidence":0.9,"importance":0.7}]. '
            "Return [] if nothing durable is stated.\n\n"
            f"User message:\n{user_text[:3000]}"
        )
        try:
            res = await llm_service.complete(
                prompt,
                system="You extract structured user memory candidates. Output strict JSON only.",
                temperature=0.0,
                max_tokens=600,
                timeout_override=20.0,
            )
            raw = res.text.strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                llm_parsed = True
                for item in parsed[:8]:
                    if isinstance(item, dict) and item.get("content"):
                        candidates.append(
                            {
                                "category": canonical_category(item.get("category", "note")),
                                "content": str(item["content"]).strip()[:500],
                                "confidence": float(item.get("confidence", 0.75)),
                                "importance": float(item.get("importance", 0.6)),
                            }
                        )
        except (LLMError, ValueError, json.JSONDecodeError) as exc:
            logger.info("LLM memory extraction unavailable/failed, using heuristics: %s", exc)

    if not llm_parsed:
        candidates = heuristic_candidates(user_text)

    saved: list[Memory] = []
    duplicates: list[dict] = []
    contradictions: list[dict] = []
    new_status = "pending" if settings.memory_require_approval else "approved"

    for c in candidates:
        content = c["content"].strip()
        if len(content) < 4:
            continue
        dup = _is_duplicate_or_similar(content, existing)
        if dup is not None:
            dup.last_used_at = datetime.now(UTC)
            dup.confidence = max(dup.confidence, min(1.0, c.get("confidence", 0.8)))
            duplicates.append({"id": str(dup.id), "content": dup.content})
            continue
        conflicts = find_contradictions(content, existing)
        mem = Memory(
            user_id=user_id,
            category=canonical_category(c.get("category", "note")),
            content=content,
            source_conversation_id=conversation_id,
            source_type="conversation",
            status=new_status,
            confidence=min(1.0, max(0.0, c.get("confidence", 0.8))),
            importance=min(1.0, max(0.0, c.get("importance", estimate_importance(content, c.get("category", "note"), c.get("confidence", 0.8))))),
            keywords=extract_keywords(content),
            last_used_at=datetime.now(UTC),
        )
        try:
            async with db.begin_nested():
                db.add(mem)
                await db.flush()
                await record_memory_history(
                    db, mem, "created", note="Auto-extracted from conversation"
                )
                for old, score in conflicts:
                    old.superseded_by = mem.id
                    old.status = "archived"
                    await record_memory_history(
                        db, old, "superseded", old_content=old.content, old_category=old.category,
                        note=f"Contradicted by newer memory (score {score:.2f})",
                    )
                    contradictions.append(
                        {
                            "superseded_id": str(old.id),
                            "superseded_content": old.content,
                            "new_content": content,
                            "score": score,
                        }
                    )
        except IntegrityError:
            continue
        existing.append(mem)
        saved.append(mem)

    if saved or duplicates:
        await db.commit()
    return {"saved": saved, "duplicates": duplicates, "contradictions": contradictions}


async def extract_memories_from_exchange(
    db: AsyncSession,
    user_id: uuid.UUID,
    user_text: str,
    assistant_text: str,
    conversation_id: uuid.UUID | None = None,
) -> list[Memory]:
    result = await extract_memories_detailed(db, user_id, user_text, assistant_text, conversation_id)
    return result["saved"]


async def retrieve_memories_with_scores(
    db: AsyncSession, user_id: uuid.UUID, query: str, limit: int = 5
) -> list[tuple[Memory, float]]:
    result = await db.execute(
        select(Memory).where(
            Memory.user_id == user_id,
            Memory.deleted_at.is_(None),
            Memory.status == "approved",
            Memory.superseded_by.is_(None),
        ).order_by(Memory.updated_at.desc()).limit(400)
    )
    memories = list(result.scalars().all())
    if not memories:
        return []
    q_keywords = set(extract_keywords(query))
    q_tokens = tokenize(query)
    scored: list[tuple[float, Memory]] = []
    for m in memories:
        m_kw = set(m.keywords or extract_keywords(m.content))
        overlap = len(q_keywords & m_kw) / max(1, len(q_keywords | m_kw)) if q_keywords else 0.0
        token_overlap = len(q_tokens & tokenize(m.content)) / max(1, len(q_tokens)) if q_tokens else 0.0
        prior = 0.08 if m.category in ("preference", "personal_knowledge", "note") else 0.0
        score = (0.65 * overlap + 0.35 * token_overlap) * (0.5 + 0.5 * (m.importance or 0.5)) + prior
        if overlap > 0 or token_overlap > 0.15 or prior > 0:
            scored.append((round(score, 4), m))
    scored.sort(key=lambda x: x[0], reverse=True)
    chosen = scored[:limit]
    now = datetime.now(UTC)
    for _, m in chosen:
        m.access_count = (m.access_count or 0) + 1
        m.last_used_at = now
    if chosen:
        await db.commit()
    return chosen


async def retrieve_relevant_memories(
    db: AsyncSession, user_id: uuid.UUID, query: str, limit: int = 5
) -> list[Memory]:
    return [m for _, m in await retrieve_memories_with_scores(db, user_id, query, limit)]
