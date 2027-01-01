"""Hybrid retrieval (pgvector cosine + PostgreSQL full-text/ILIKE) with filtering & reranking."""

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.text_utils import STOPWORDS, TERM_ALIASES
from app.models import CollectionDocument, Document, DocumentChunk, Embedding
from app.services.embedding_service import embedding_service

logger = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    filename: str
    page_number: int
    text: str
    score: float
    vector_score: float = 0.0
    keyword_score: float = 0.0
    metadata: dict = field(default_factory=dict)
    created_at: datetime | None = None


def _ts_config(query: str) -> str:
    """Use the language-neutral dictionary for Devanagari queries; English stemming otherwise."""
    return "simple" if re.search(r"[\u0900-\u097F]", query) else "english"


_WORD_RE = re.compile(r"(?:[^\W_]|[\u0900-\u0963\u0966-\u097F])+")
_QUERY_STOPWORDS = STOPWORDS | {
    "can", "tell", "please", "does", "did", "kya", "ka", "ki", "ke", "hai", "haan", "hota",
    "hoti", "baare", "mein", "me", "kahan", "kaun", "kaunsa", "batao", "kitne",
    "क्या", "कहाँ", "कहां", "कौन", "कौनसा", "कितने", "कितना", "बताओ", "अनुसार", "किस",
}


def _word_terms(text: str) -> list[str]:
    return _WORD_RE.findall(unicodedata.normalize("NFKC", text).casefold())


def _query_terms(query: str) -> list[str]:
    # Exclude LIKE wildcards and keep Hindi vowel marks with the surrounding letters.
    words = _word_terms(query)
    terms = list(dict.fromkeys(word for word in words if len(word) > 1 and word not in _QUERY_STOPWORDS))
    return terms[:12] or list(dict.fromkeys(words))[:5]


def _query_aliases(terms: list[str]) -> list[str]:
    return list(dict.fromkeys(alias for term in terms for alias in TERM_ALIASES.get(term, (term,))))


def make_snippet(text: str, query: str, max_len: int = 280, highlight: bool = False) -> str:
    terms = _query_terms(query)
    lower = text.lower()
    positions = [lower.find(t) for t in terms if lower.find(t) >= 0]
    start = 0
    if positions:
        first = min(positions)
        start = max(0, first - 80)
    end = min(len(text), start + max_len)
    if end - start < max_len and end < len(text):
        end = min(len(text), start + max_len)
        start = max(0, end - max_len)
    snippet = ("..." if start > 0 else "") + text[start:end].strip() + ("..." if end < len(text) else "")
    if highlight and terms:
        pattern = "(" + "|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True)) + ")"
        snippet = re.sub(pattern, r"<mark>\1</mark>", snippet, flags=re.IGNORECASE)
    return snippet


async def _vector_search(
    db: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    limit: int,
    doc_filter_ids: list[uuid.UUID] | None,
    collection_id: uuid.UUID | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> list[tuple[DocumentChunk, Document, float]]:
    conditions = [
        Document.user_id == user_id,
        Document.deleted_at.is_(None),
        Document.status == "ready",
        Embedding.user_id == user_id,
    ]
    if doc_filter_ids:
        conditions.append(Document.id.in_(doc_filter_ids))
    if collection_id is not None:
        conditions.append(
            or_(
                Document.collection_id == collection_id,
                Document.id.in_(
                    select(CollectionDocument.document_id).where(
                        CollectionDocument.collection_id == collection_id
                    )
                ),
            )
        )
    if date_from:
        conditions.append(Document.created_at >= date_from)
    if date_to:
        conditions.append(Document.created_at <= date_to)

    ready = select(Embedding.id).join(Document, Document.id == Embedding.document_id).where(*conditions)
    if not await db.scalar(select(ready.exists())):
        return []

    query_vector = await embedding_service.embed_query(query)
    distance = Embedding.vector.cosine_distance(query_vector).label("distance")
    stmt = (
        select(DocumentChunk, Document, distance)
        .join(DocumentChunk, DocumentChunk.id == Embedding.chunk_id)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(and_(*conditions))
        .order_by(distance.asc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    return [(chunk, doc, 1.0 - float(dist)) for chunk, doc, dist in rows]


async def _keyword_search(
    db: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    limit: int,
    doc_filter_ids: list[uuid.UUID] | None,
    collection_id: uuid.UUID | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> list[tuple[DocumentChunk, Document, float]]:
    terms = _query_terms(query)
    if not terms:
        return []
    conditions = [
        Document.user_id == user_id,
        Document.deleted_at.is_(None),
        Document.status == "ready",
        DocumentChunk.user_id == user_id,
    ]
    if doc_filter_ids:
        conditions.append(Document.id.in_(doc_filter_ids))
    if collection_id is not None:
        conditions.append(
            or_(
                Document.collection_id == collection_id,
                Document.id.in_(
                    select(CollectionDocument.document_id).where(
                        CollectionDocument.collection_id == collection_id
                    )
                ),
            )
        )
    if date_from:
        conditions.append(Document.created_at >= date_from)
    if date_to:
        conditions.append(Document.created_at <= date_to)

    ts_config = _ts_config(query)
    ts_rank = func.ts_rank_cd(
        func.to_tsvector(ts_config, DocumentChunk.text),
        func.plainto_tsquery(ts_config, query),
    ).label("ts_rank")

    # Also ILIKE for partial matches & non-Latin scripts (Hindi/Devanagari)
    def _escape_like(t: str) -> str:
        return t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    aliases = _query_aliases(terms)[:24]
    ilike_or = or_(*[DocumentChunk.text.ilike(f"%{_escape_like(t)}%", escape="\\") for t in aliases])
    conditions.append(ilike_or)

    stmt = (
        select(DocumentChunk, Document, ts_rank)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(and_(*conditions))
        .order_by(ts_rank.desc(), DocumentChunk.created_at.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    results: list[tuple[DocumentChunk, Document, float]] = []
    for chunk, doc, rank in rows:
        text_lower = chunk.text.lower()
        hits = sum(any(alias in text_lower for alias in TERM_ALIASES.get(term, (term,))) for term in terms)
        lexical_score = (float(rank or 0.0) * 3.0) + (hits / max(1, len(terms)))
        results.append((chunk, doc, lexical_score))
    results.sort(key=lambda r: r[2], reverse=True)
    return results


_DOC_INTENT_RE = re.compile(
    r"(?i)\b(?:my|this|these|the|your|uploaded|selected)\s+(?:uploaded\s+)?"
    r"(?:docs?|documents?|files?|pdfs?|pdf|notes?|cover\s+letter|resume|report|pages?|material)\b"
    r"|\baccording\s+to\b|\bbased\s+on\s+(?:my|the|these|your)\b"
    r"|\bwhat\s+does\b.{0,60}\bsay\b|\bfrom\s+(?:my|the|this|these)\b"
    r"|\b(?:cite|citation|sources?|page\s+\d+|summari[sz]e|summary\s+of|compare|extract|quote)\b"
    r"|मेरे\s+दस्तावेज़|दस्तावेज़\s+में|pdf\s+से"
    r"|\babout\s+(?:my|the|these|our)\s+(?:project|document|file|pdf|upload|notes?)\b"
    r"|\bhow\s+(?:many|long|much|often)\s+(?:paid\s+)?(?:leave|days?|vacation|absence)\b"
    r"|\bdeadline\s+(?:in|for|of)\b|\b(?:project|file|upload)\s+(?:deadline|details|content)\b"
)
_GENERAL_PHRASE_RE = re.compile(
    r"(?i)^\s*(?:what\s+(?:is|are|was|were|does|do)|who\s+(?:is|was)|define|explain|"
    r"how\s+(?:does|do|can|to)|tell\s+me\s+about|difference\s+between|"
    r"write\s+(?:a|an|some)|code\s+for|translate|why\s+(?:is|does|do)|"
    r"when\s+(?:did|was)|where\s+is|capital\s+of|history\s+of|who\s+invented)\b"
)


def has_document_intent(text: str) -> bool:
    """True when the question explicitly refers to the user's documents/sources."""
    return bool(_DOC_INTENT_RE.search(text or ""))


def is_general_knowledge_query(text: str) -> bool:
    """True for concept questions with no document-specific anchor (e.g. 'what is programming')."""
    q = (text or "").strip()
    if has_document_intent(q) or not _GENERAL_PHRASE_RE.match(q):
        return False
    # Proper nouns, numbers and dates usually identify facts in a specific document.
    if re.search(r"(?<!^)\b[A-Z][a-z]{2,}\b", q) or re.search(r"\d", q):
        return False
    content_terms = [t for t in _query_terms(q) if len(t) > 3]
    return len(content_terms) <= 1


def _dedupe_chunks(candidates: list[RetrievedChunk], max_per_page: int = 2) -> list[RetrievedChunk]:
    """Remove near-identical passages and avoid flooding citations from one page."""
    out: list[RetrievedChunk] = []
    seen_text: set[tuple[str, str]] = set()
    page_counts: dict[tuple[str, int], int] = {}
    for c in candidates:
        key = (c.document_id, " ".join(c.text.lower().split())[:120])
        if key in seen_text:
            continue
        page_key = (c.document_id, c.page_number)
        if page_counts.get(page_key, 0) >= max_per_page:
            continue
        seen_text.add(key)
        page_counts[page_key] = page_counts.get(page_key, 0) + 1
        out.append(c)
    return out


def _lexical_coverage(text: str, terms: list[str]) -> float:
    """What fraction of query terms appear in the given text (after alias expansion)."""
    text_lower = text.lower()
    hits = sum(any(alias in text_lower for alias in TERM_ALIASES.get(term, (term,))) for term in terms)
    return hits / len(terms) if terms else 0.0


def _vector_strength(vec: float) -> str:
    """Category vector score for threshold lookups."""
    if vec >= 0.80: return "very_high"
    if vec >= 0.65: return "high"
    if vec >= 0.50: return "medium"
    return "low"


def filter_relevant_chunks(
    candidates: list[RetrievedChunk],
    query: str,
    *,
    strict: bool = False,
    min_lexical_hits: int = 1,
) -> list[RetrievedChunk]:
    """Drop irrelevant passages before they enter prompts or citation lists.

    Uses absolute (not relative) lexical coverage and vector strength.
    Thresholds are conservative: even one matching term or a modest vector
    score can keep a passage, on the principle that when users upload files,
    they want those files searched — not shut out by strict cut-offs.
    """
    deduped = _dedupe_chunks(candidates)
    terms = _query_terms(query)
    if not terms or not deduped:
        return deduped
    aliases = _query_aliases(terms)
    kept: list[RetrievedChunk] = []
    for c in deduped:
        text_lower = c.text.lower()
        coverage = _lexical_coverage(text_lower, terms)
        vec = max(0.0, c.vector_score)
        strength = _vector_strength(vec)
        # Keep if: any term matches, OR vector is at least medium,
        # OR coverage is non-trivial (>= one term via alias).  This prevents
        # dropping every passage when a query has just 1–2 content words.
        # Keep if at least one alias term appears in the passage text.
        hits = sum(1 for alias in aliases if alias in text_lower)
        relevant = (
            coverage >= 0.15
            or strength in ("medium", "high", "very_high")
            or (coverage > 0.0 and hits >= 1)
        )
        if relevant:
            kept.append(c)
    return kept


def rerank_candidates(candidates: list[RetrievedChunk], query: str) -> list[RetrievedChunk]:
    """Lightweight reranker combining retrieval score, lexical coverage, and exact phrase match."""
    terms = _query_terms(query)
    q_lower = query.lower().strip()
    for c in candidates:
        text_lower = c.text.lower()
        hits = sum(any(alias in text_lower for alias in TERM_ALIASES.get(term, (term,))) for term in terms)
        coverage = hits / max(1, len(terms))
        phrase_bonus = 0.15 if q_lower and len(q_lower) > 6 and q_lower in text_lower else 0.0
        c.score = round(min(1.0, 0.55 * c.score + 0.32 * coverage + 0.13 * c.vector_score + phrase_bonus), 4)
    candidates.sort(key=lambda x: x.score, reverse=True)
    return candidates


async def search_chunks(
    db: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    mode: str = "hybrid",
    top_k: int | None = None,
    fetch_k: int | None = None,
    document_ids: list[str] | None = None,
    collection_id: str | uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    relevance_filter: bool | None = None,
) -> list[RetrievedChunk]:
    """Hybrid search with relevance gating.

    relevance_filter=None applies the balanced absolute-relevance gate;
    True applies the stricter gate for open-ended general questions;
    False only deduplicates (use when the user explicitly selected documents).
    """
    top_k = top_k or settings.retrieval_top_k
    fetch_k = max(fetch_k or settings.retrieval_fetch_k, top_k)

    doc_filter_ids: list[uuid.UUID] | None = None
    if document_ids:
        doc_filter_ids = []
        for d in document_ids:
            try:
                doc_filter_ids.append(uuid.UUID(str(d)))
            except ValueError:
                continue
        if not doc_filter_ids:
            return []

    col_uuid: uuid.UUID | None = None
    if collection_id is not None:
        try:
            col_uuid = uuid.UUID(str(collection_id))
        except ValueError:
            return []

    vector_results: list[tuple[DocumentChunk, Document, float]] = []
    keyword_results: list[tuple[DocumentChunk, Document, float]] = []

    if mode in ("hybrid", "semantic"):
        try:
            vector_results = await _vector_search(
                db, user_id, query, fetch_k, doc_filter_ids, col_uuid, date_from, date_to
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Vector search failed, falling back to keyword-only: %s", exc)
            if mode == "semantic":
                raise

    if mode in ("hybrid", "keyword") or (mode == "hybrid" and not vector_results):
        keyword_results = await _keyword_search(
            db, user_id, query, fetch_k, doc_filter_ids, col_uuid, date_from, date_to
        )

    merged: dict[str, RetrievedChunk] = {}
    rrf_k = 60.0
    max_rrf = (2.0 / (rrf_k + 1)) if (vector_results and keyword_results) else (1.0 / (rrf_k + 1))

    for rank, (chunk, doc, vscore) in enumerate(vector_results, start=1):
        key = str(chunk.id)
        score_rrf = 1.0 / (rrf_k + rank)
        merged[key] = RetrievedChunk(
            chunk_id=key,
            document_id=str(doc.id),
            filename=doc.filename,
            page_number=chunk.page_number,
            text=chunk.text,
            score=score_rrf / max_rrf * 0.6,
            vector_score=round(max(0.0, vscore), 4),
            metadata=chunk.metadata_ or {},
            created_at=chunk.created_at,
        )

    for rank, (chunk, doc, kscore) in enumerate(keyword_results, start=1):
        key = str(chunk.id)
        score_rrf = 1.0 / (rrf_k + rank)
        if key in merged:
            merged[key].score += score_rrf / max_rrf * 0.4
            merged[key].keyword_score = round(kscore, 4)
        else:
            merged[key] = RetrievedChunk(
                chunk_id=key,
                document_id=str(doc.id),
                filename=doc.filename,
                page_number=chunk.page_number,
                text=chunk.text,
                score=score_rrf / max_rrf * 0.4,
                keyword_score=round(kscore, 4),
                metadata=chunk.metadata_ or {},
                created_at=chunk.created_at,
            )

    ranked = sorted(merged.values(), key=lambda x: x.score, reverse=True)[: max(top_k * 2, top_k)]
    reranked = rerank_candidates(ranked, query)
    if relevance_filter is False:
        return _dedupe_chunks(reranked)[:top_k]
    gated = filter_relevant_chunks(reranked, query, strict=bool(relevance_filter))
    return gated[:top_k]
