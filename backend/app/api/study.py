import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user
from app.db.base import get_db
from app.models import Document, StudyDeck, StudyProgress, User
from app.services.retrieval_service import search_chunks
from app.services.verification_service import verify_answer

router = APIRouter(prefix="/study", tags=["study"])


class StudyGenerateRequest(BaseModel):
    topic: str = Field(min_length=2, max_length=300)
    document_ids: list[str] = Field(default_factory=list)
    kind: str = Field(default="flashcards", pattern="^(flashcards|quiz|exam|summary)$")
    count: int = Field(default=6, ge=2, le=20)
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")
    language: str = Field(default="en", pattern="^(en|hi)$")
    # When True, also use the user's uploaded documents if available; off by default
    # for general-topic study mode (see chat_service relevance filtering).
    use_documents: bool = Field(default=False, ge=0, le=1)


class ReviewRequest(BaseModel):
    item_id: str
    score: float = Field(ge=0.0, le=1.0)


def _make_items(kind: str, topic: str, chunks, count: int) -> list[dict]:
    items = []
    for i, c in enumerate(chunks[:count], start=1):
        text = " ".join(c.text.split())
        sentence = text.split(". ")[0][:220].strip() or text[:220]
        answer = text[:500]
        base = {
            "id": f"item-{i}",
            "source": {"document_id": c.document_id, "filename": c.filename, "page_number": c.page_number, "chunk_id": c.chunk_id},
        }
        if kind == "quiz":
            distractor = "This is not supported by the cited source passage." 
            items.append({**base, "question": f"According to the source, which statement about {topic} is correct?", "options": [sentence, distractor, "The document does not mention this topic."], "answer": sentence, "explanation": answer})
        elif kind == "exam":
            items.append({**base, "question": f"Explain: {sentence}", "rubric": ["States the key point", "Uses source evidence", "Is factually grounded"], "answer": answer})
        elif kind == "summary":
            items.append({**base, "heading": f"Key point {i}", "summary": answer, "answer": answer})
        else:
            items.append({**base, "front": f"What does the source say about: {topic} ({i})?", "back": answer, "answer": answer})
    return items


def _next_review(box: int) -> datetime:
    days = [0, 1, 3, 7, 14, 30][max(0, min(box, 5))]
    return datetime.now(UTC) + timedelta(days=days)


@router.post("/generate")
async def generate_study(payload: StudyGenerateRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owned_ids = []
    if payload.document_ids:
        parsed = []
        for raw in payload.document_ids:
            try:
                parsed.append(uuid.UUID(str(raw)))
            except ValueError:
                continue
        if parsed:
            rows = (await db.execute(select(Document.id).where(Document.user_id == user.id, Document.deleted_at.is_(None), Document.id.in_(parsed)))).scalars().all()
            owned_ids = [str(r) for r in rows]
        if not owned_ids and payload.use_documents:
            raise HTTPException(status_code=404, detail="No selected documents were found")
    # If user didn't select documents and isn't forcing doc usage, search chunks anyway
    # (the retrieval service will filter based on relevance/intent; if no chunks found, we'll
    # fall back to LLM-generated study items with web references).
    chunks = await search_chunks(db, user.id, payload.topic, mode="hybrid", top_k=payload.count, document_ids=owned_ids or None)
    if not chunks and not payload.use_documents:
        # No document chunks found for a general topic; generate study items from LLM knowledge
        # with web references. We'll still create a deck but mark it as knowledge-based.
        pass
    if chunks:
        items = _make_items(payload.kind, payload.topic, chunks, payload.count)
        citations = [{"index": i + 1, "document_id": c.document_id, "filename": c.filename, "page_number": c.page_number, "chunk_id": c.chunk_id, "snippet": c.text[:260], "score": c.score} for i, c in enumerate(chunks[:payload.count])]
        answer_text = "\n\n".join(
            f"[{index}] **Source (p. {item['source']['page_number']}):** {item['answer']}"
            for index, item in enumerate(items, start=1)
        )
        verification = verify_answer(answer_text, chunks[:payload.count], citations)
    else:
        # No document chunks: generate from LLM knowledge with a note about source
        from app.services.llm_service import llm_service
        if llm_service.is_configured():
            prompt = (
                f"Create a study guide for the topic: {payload.topic}. "
                "Output in Markdown with sections: explanation, key concepts, example, revision notes, "
                "and 5 multiple-choice questions with answers. "
                "State clearly that this is general knowledge, not from the user's uploaded documents. "
                "Use 'Sources: General model knowledge' for all citations."
            )
            system = (
                "You are a helpful educational assistant. Provide clear, accurate educational content. "
                "State when content is from general knowledge rather than source documents. "
                "Generate exactly 5 MCQs with answers and explanations."
            )
            try:
                res = await llm_service.complete(prompt, system=system, max_tokens=1500, timeout_override=30.0)
                answer_text = res.text
                # Create minimal citations indicating general knowledge
                citations = [{"index": i, "document_id": "general", "filename": "General Knowledge", "page_number": 0, "chunk_id": f"gen-{i}", "snippet": "General knowledge", "score": 1.0} for i in range(1, 6)]
                verification = verify_answer(answer_text, [], citations)
            except Exception:
                answer_text = f"# Study Topic: {payload.topic}\n\nGeneral knowledge overview could not be generated. Please configure an LLM API key or upload relevant documents."
                citations = []
                verification = {"evidence": [], "coverage_score": 0.0, "retrieval_confidence": 0.0, "unsupported": [], "conflicts": [], "information_unavailable": True, "summary": "", "claims": []}
        else:
            answer_text = f"# Study Topic: {payload.topic}\n\nGeneral knowledge overview could not be generated. Please configure an LLM API key or upload relevant documents."
            citations = []
            verification = {"evidence": [], "coverage_score": 0.0, "retrieval_confidence": 0.0, "unsupported": [], "conflicts": [], "information_unavailable": True, "summary": "", "claims": []}
    deck = StudyDeck(
        user_id=user.id,
        title=f"{payload.kind.title()}: {payload.topic}"[:250],
        kind=payload.kind,
        language=payload.language,
        difficulty=payload.difficulty,
        document_ids=owned_ids,
        items=items if chunks else [],
        source_citations=citations,
    )
    db.add(deck)
    await db.flush()
    # seed progress
    for item in items:
        db.add(StudyProgress(user_id=user.id, deck_id=deck.id, item_id=item["id"], next_review_at=datetime.now(UTC)))
    await db.commit()
    await db.refresh(deck)
    return {"id": str(deck.id), "title": deck.title, "kind": deck.kind, "language": deck.language, "difficulty": deck.difficulty, "items": deck.items, "source_citations": deck.source_citations, "verification": verification.to_dict(), "created_at": deck.created_at.isoformat()}


@router.get("/decks")
async def list_decks(limit: int = Query(default=50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(StudyDeck).where(StudyDeck.user_id == user.id).order_by(StudyDeck.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(r.id), "title": r.title, "kind": r.kind, "language": r.language, "difficulty": r.difficulty, "item_count": len(r.items), "created_at": r.created_at.isoformat()} for r in rows]


@router.get("/decks/{deck_id}")
async def get_deck(deck_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = (await db.execute(select(StudyDeck).where(StudyDeck.id == deck_id, StudyDeck.user_id == user.id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Study deck not found")
    progress = (await db.execute(select(StudyProgress).where(StudyProgress.deck_id == deck_id, StudyProgress.user_id == user.id))).scalars().all()
    return {"id": str(row.id), "title": row.title, "kind": row.kind, "language": row.language, "difficulty": row.difficulty, "items": row.items, "source_citations": row.source_citations, "progress": [{"item_id": p.item_id, "box": p.box, "next_review_at": p.next_review_at.isoformat(), "last_score": p.last_score} for p in progress]}


@router.post("/decks/{deck_id}/review")
async def review_item(deck_id: uuid.UUID, payload: ReviewRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = (await db.execute(select(StudyProgress).where(StudyProgress.deck_id == deck_id, StudyProgress.user_id == user.id, StudyProgress.item_id == payload.item_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Study item not found")
    row.last_score = payload.score
    row.repetitions += 1
    if settings.study_spaced_repetition_enabled:
        row.box = min(5, row.box + 1) if payload.score >= 0.7 else max(0, row.box - 1)
        row.ease_factor = max(1.3, min(3.0, row.ease_factor + (0.1 if payload.score >= 0.8 else -0.2)))
        row.next_review_at = _next_review(row.box)
    else:
        row.next_review_at = datetime.now(UTC)
    await db.commit()
    return {"item_id": row.item_id, "box": row.box, "next_review_at": row.next_review_at.isoformat(), "last_score": row.last_score}


@router.get("/due")
async def due_items(limit: int = Query(default=20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    now = datetime.now(UTC)
    rows = (await db.execute(
        select(StudyProgress, StudyDeck).join(StudyDeck, StudyDeck.id == StudyProgress.deck_id)
        .where(StudyProgress.user_id == user.id, StudyProgress.next_review_at <= now)
        .order_by(StudyProgress.next_review_at.asc()).limit(limit)
    )).all()
    return [{"deck_id": str(d.id), "deck_title": d.title, "item_id": p.item_id, "box": p.box, "next_review_at": p.next_review_at.isoformat()} for p, d in rows]
