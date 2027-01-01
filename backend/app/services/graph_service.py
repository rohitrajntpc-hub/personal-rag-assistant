"""Knowledge Graph: entity canonicalization, provenance-backed relationships and subgraph queries."""

import json
import logging
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.text_utils import sentences, tokenize
from app.models import (
    Document,
    DocumentChunk,
    GraphEntity,
    GraphRelationship,
    GraphRelationshipSource,
    Memory,
)
from app.services.llm_service import LLMError, llm_service

logger = logging.getLogger(__name__)

_COMMON_CAPS = {
    "The", "This", "That", "These", "Those", "There", "However", "Therefore", "Also",
    "When", "Where", "What", "Which", "While", "After", "Before", "During", "Since",
    "Employees", "Company", "Policy", "Document", "Section", "Table", "Figure", "Page",
    "Note", "Notes", "Summary", "Introduction", "Conclusion", "Overview", "Requirements",
    "Please", "Thank", "If", "In", "On", "At", "For", "From", "With", "And", "But",
}

_ENTITY_RE = re.compile(r"\b[A-Z][A-Za-z0-9]+(?:[ -][A-Z][A-Za-z0-9]+){0,3}\b")
_HINDI_RE = re.compile(r"[\u0900-\u097F][\u0900-\u097F0-9]{2,}")

_RELATION_PATTERNS = [
    (
        re.compile(
            r"\b(?P<s>[^.,;।\n]{2,80}?)\s+"
            r"(?P<verb>works at|works for|is employed at|works on|"
            r"leads|manages|owns|created|founded|uses|requires|depends on|supports|"
            r"belongs to|part of|contains|includes|is maintained by|is managed by)\s+"
            r"(?P<o>[^.,;।\n]{2,80}?)(?=[.,;।\n]|$)",
            re.I,
        ),
        "relation_from_verb",
    ),
    (
        re.compile(
            r"\b(?P<s>[^.,;।\n]{2,80}?)\s+(?P<verb>is a|is an|is the|are the|are|was a|were)\s+"
            r"(?P<o>[^.,;।\n]{2,80}?)(?=[.,;।\n]|$)",
            re.I,
        ),
        "is_a",
    ),
]


@dataclass(frozen=True)
class Statement:
    subject: str
    relation: str
    obj: str
    snippet: str
    confidence: float


def canonical_name(name: str) -> str:
    return " ".join(str(name or "").strip().lower().split())[:250]


def _clean_entity(raw: str) -> str:
    s = " ".join(str(raw or "").strip(" \t-:,()[]\"'").split())
    s = re.sub(r"^(?:the|a|an|my|our|his|her|their|this|that)\s+", "", s, flags=re.I)
    return s.strip(" .,-:")[:250]


def _looks_like_entity(text: str) -> bool:
    if not text or len(text) < 3 or len(text) > 120:
        return False
    if any(w in _COMMON_CAPS for w in text.split()[:1]):
        return False
    if text.lower() in {"the", "this", "that", "user", "system", "company"}:
        return False
    return True


def extract_entities(text: str, limit: int = 12) -> list[str]:
    out: list[str] = []
    for m in _ENTITY_RE.finditer(text or ""):
        cand = _clean_entity(m.group(0))
        if _looks_like_entity(cand) and cand not in out:
            out.append(cand)
    for m in _HINDI_RE.finditer(text or ""):
        cand = m.group(0)
        if cand not in out and len(tokenize(cand)) >= 1:
            out.append(cand)
    return out[:limit]


def extract_statements(text: str, limit: int = 20) -> list[Statement]:
    """Deterministic, source-backed subject-relation-object extraction."""
    statements: list[Statement] = []
    seen: set[tuple[str, str, str]] = set()
    for sentence in sentences(text, min_len=15, max_len=600):
        for pattern, kind in _RELATION_PATTERNS:
            for m in pattern.finditer(sentence):
                subj = _clean_entity(m.group("s"))
                obj = _clean_entity(m.group("o"))
                if not (subj and obj) or subj.lower() == obj.lower():
                    continue
                if not (_looks_like_entity(subj) or len(subj.split()) <= 3):
                    continue
                if kind == "is_a" and not (_looks_like_entity(subj) or _looks_like_entity(obj)):
                    continue
                relation = re.sub(r"[^a-z0-9_]+", "_", m.group("verb").lower()).strip("_")[:60] or "related_to"
                if kind == "is_a" and relation in ("is", "are", "was", "were"):
                    relation = "is_a"
                elif relation in ("works", "is", "are", "was", "were"):
                    continue
                key = (canonical_name(subj), relation, canonical_name(obj))
                if key in seen:
                    continue
                seen.add(key)
                statements.append(
                    Statement(subj[:120], relation, obj[:120], sentence[:400], 0.72 if kind == "relation_from_verb" else 0.65)
                )
                if len(statements) >= limit:
                    return statements
    return statements


async def extract_statements_with_llm(text: str, limit: int = 20) -> tuple[list[Statement], bool]:
    """Try structured LLM extraction; return (statements, used_llm)."""
    if not (llm_service.is_configured() and (settings.gemini_api_key.strip() or settings.groq_api_key.strip())):
        return extract_statements(text, limit), False
    prompt = (
        "Extract factual subject-relation-object triples strictly from the passage. "
        'Return ONLY JSON: [{"subject":"...","relation":"snake_case","object":"...","confidence":0.8}]. '
        "Use short canonical names. Do not invent facts or relations not in the text. "
        "Return [] if none.\n\nPassage:\n" + text[:4000]
    )
    try:
        res = await llm_service.complete(
            prompt,
            system="You extract knowledge graph triples. Output strict JSON only.",
            temperature=0.0,
            max_tokens=900,
            timeout_override=20.0,
        )
        raw = res.text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise ValueError("Expected JSON list")
        out: list[Statement] = []
        for item in parsed[:limit]:
            if not isinstance(item, dict):
                continue
            s, o = _clean_entity(item.get("subject")), _clean_entity(item.get("object"))
            rel = re.sub(r"[^a-z0-9_]+", "_", str(item.get("relation", "")).lower()).strip("_")[:60]
            if s and o and rel and s.lower() != o.lower():
                try:
                    conf = float(item.get("confidence", 0.75))
                except (TypeError, ValueError):
                    conf = 0.75
                out.append(Statement(s[:120], rel, o[:120], text[:400], min(1.0, max(0.0, conf))))
        return (out, True) if out else (extract_statements(text, limit), False)
    except (LLMError, ValueError, json.JSONDecodeError) as exc:
        logger.info("LLM graph extraction unavailable, using deterministic extractor: %s", exc)
        return extract_statements(text, limit), False


async def get_or_create_entity(
    db: AsyncSession, user_id: uuid.UUID, name: str, *, description: str = "", entity_type: str = "concept"
) -> GraphEntity:
    canon = canonical_name(name)
    if not canon:
        raise ValueError("Entity name is empty")
    existing = await db.execute(
        select(GraphEntity).where(
            GraphEntity.user_id == user_id,
            GraphEntity.canonical_name == canon,
            GraphEntity.merged_into_id.is_(None),
        )
    )
    row = existing.scalar_one_or_none()
    if row is not None:
        return row
    entity = GraphEntity(
        user_id=user_id,
        name=name.strip()[:250],
        canonical_name=canon,
        entity_type=entity_type[:50],
        description=description[:2000],
    )
    try:
        async with db.begin_nested():
            db.add(entity)
            await db.flush()
    except IntegrityError:
        # begin_nested() already rolled back to the savepoint; rolling back the
        # outer transaction here would discard every entity/edge written earlier.
        again = await db.execute(
            select(GraphEntity).where(
                GraphEntity.user_id == user_id,
                GraphEntity.canonical_name == canon,
                GraphEntity.merged_into_id.is_(None),
            )
        )
        found = again.scalar_one_or_none()
        if found is None:
            raise
        return found
    return entity


async def add_relationship(
    db: AsyncSession,
    user_id: uuid.UUID,
    subject: str,
    relation: str,
    obj: str,
    *,
    confidence: float = 0.75,
    source_type: str = "manual",
    document_id: uuid.UUID | None = None,
    chunk_id: uuid.UUID | None = None,
    memory_id: uuid.UUID | None = None,
    page_number: int | None = None,
    snippet: str = "",
) -> tuple[GraphRelationship, bool]:
    """Create or reinforce an edge, always recording provenance. Returns (edge, created)."""
    src = await get_or_create_entity(db, user_id, subject)
    dst = await get_or_create_entity(db, user_id, obj)
    rel = re.sub(r"[^a-z0-9_]+", "_", str(relation).lower()).strip("_")[:80]
    if not rel or src.id == dst.id:
        raise ValueError("Invalid relationship")
    found = await db.execute(
        select(GraphRelationship).where(
            GraphRelationship.user_id == user_id,
            GraphRelationship.source_entity_id == src.id,
            GraphRelationship.target_entity_id == dst.id,
            GraphRelationship.relation == rel,
            GraphRelationship.status == "active",
        )
    )
    edge = found.scalar_one_or_none()
    created = edge is None
    if edge is None:
        edge = GraphRelationship(
            user_id=user_id,
            source_entity_id=src.id,
            target_entity_id=dst.id,
            relation=rel,
            confidence=min(1.0, max(0.0, confidence)),
            status="active",
        )
        try:
            async with db.begin_nested():
                db.add(edge)
                await db.flush()
        except IntegrityError:
            # Savepoint rollback is automatic; never discard the outer transaction.
            again = await db.execute(
                select(GraphRelationship).where(
                    GraphRelationship.user_id == user_id,
                    GraphRelationship.source_entity_id == src.id,
                    GraphRelationship.target_entity_id == dst.id,
                    GraphRelationship.relation == rel,
                    GraphRelationship.status == "active",
                )
            )
            edge = again.scalar_one_or_none()
            if edge is None:
                raise
            created = False
    else:
        n = (await db.execute(
            select(func.count(GraphRelationshipSource.id)).where(
                GraphRelationshipSource.relationship_id == edge.id
            )
        )).scalar_one()
        # Multiple independent sources raise confidence; single source keeps it bounded
        edge.confidence = min(1.0, max(edge.confidence, confidence) + (0.05 if n >= 1 else 0.0))
    try:
        async with db.begin_nested():
            db.add(
                GraphRelationshipSource(
                    relationship_id=edge.id,
                    user_id=user_id,
                    source_type=source_type[:20],
                    document_id=document_id,
                    chunk_id=chunk_id,
                    memory_id=memory_id,
                    page_number=page_number,
                    snippet=(snippet or "")[:1000],
                )
            )
            await db.flush()
    except IntegrityError:
        # Provenance uniqueness conflicts (e.g. concurrent identical sources)
        # must not poison the outer transaction for subsequent statements.
        logger.info("Duplicate relationship provenance skipped for edge %s", edge.id)
    return edge, created


async def build_graph_from_sources(
    db: AsyncSession, user_id: uuid.UUID, *, document_ids: list[uuid.UUID] | None = None,
    include_memories: bool = True, max_statements: int = 250,
) -> dict:
    """Extract entities and provenance-backed edges from the user's chunks and memories."""
    chunk_stmt = (
        select(DocumentChunk)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            DocumentChunk.user_id == user_id,
            Document.deleted_at.is_(None),
        )
    )
    if document_ids:
        chunk_stmt = chunk_stmt.where(DocumentChunk.document_id.in_(document_ids))
    chunks = list((await db.execute(chunk_stmt.limit(300))).scalars().all())
    memories: list[Memory] = []
    if include_memories:
        memories = list((await db.execute(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.deleted_at.is_(None),
                Memory.status == "approved",
                Memory.superseded_by.is_(None),
            ).limit(100)
        )).scalars().all())

    sources = [(c.text, "document", c.document_id, c.id, None, c.page_number) for c in chunks]
    sources += [(m.content, "memory", None, None, m.id, None) for m in memories]

    created_edges = 0
    reused_edges = 0
    statements_seen = 0
    llm_used = False
    for text, source_type, doc_id, chunk_id, mem_id, page in sources[:max_statements]:
        if statements_seen >= max_statements:
            break
        try:
            extracted, used_llm = await extract_statements_with_llm(text, limit=8)
            llm_used = llm_used or used_llm
        except Exception as exc:  # noqa: BLE001
            logger.info("Graph extraction skipped for one source: %s", exc)
            continue
        for st in extracted[:8 - statements_seen % 8]:
            statements_seen += 1
            try:
                _, created = await add_relationship(
                    db, user_id, st.subject, st.relation, st.obj,
                    confidence=st.confidence, source_type=source_type,
                    document_id=doc_id, chunk_id=chunk_id, memory_id=mem_id,
                    page_number=page, snippet=st.snippet,
                )
                if created:
                    created_edges += 1
                else:
                    reused_edges += 1
            except (ValueError, IntegrityError):
                continue
    await db.commit()
    return {
        "sources_scanned": len(sources[:max_statements]),
        "statements_extracted": statements_seen,
        "edges_created": created_edges,
        "edges_reinforced": reused_edges,
        "extraction_mode": "llm" if llm_used else "deterministic",
    }


def _entity_out(e: GraphEntity, degree: int = 0) -> dict:
    return {
        "id": str(e.id), "name": e.name, "canonical_name": e.canonical_name,
        "entity_type": e.entity_type, "description": e.description, "aliases": e.aliases,
        "degree": degree, "created_at": e.created_at.isoformat(),
    }


def _relationship_out(r: GraphRelationship, src: GraphEntity, dst: GraphEntity, sources: list[GraphRelationshipSource]) -> dict:
    return {
        "id": str(r.id), "source_entity_id": str(r.source_entity_id),
        "target_entity_id": str(r.target_entity_id),
        "source_name": src.name, "target_name": dst.name,
        "relation": r.relation, "confidence": r.confidence, "status": r.status,
        "sources": [
            {
                "id": str(s.id), "source_type": s.source_type,
                "document_id": str(s.document_id) if s.document_id else None,
                "chunk_id": str(s.chunk_id) if s.chunk_id else None,
                "memory_id": str(s.memory_id) if s.memory_id else None,
                "page_number": s.page_number, "snippet": s.snippet,
            }
            for s in sources
        ],
    }


async def get_graph_snapshot(
    db: AsyncSession, user_id: uuid.UUID, *, q: str | None = None, limit: int = 200
) -> dict:
    entities = list((await db.execute(
        select(GraphEntity).where(GraphEntity.user_id == user_id, GraphEntity.merged_into_id.is_(None))
    )).scalars().all())
    rels = list((await db.execute(
        select(GraphRelationship).where(GraphRelationship.user_id == user_id, GraphRelationship.status == "active")
    )).scalars().all())
    srcs = list((await db.execute(
        select(GraphRelationshipSource).where(GraphRelationshipSource.user_id == user_id)
    )).scalars().all())
    by_rel: dict[uuid.UUID, list[GraphRelationshipSource]] = {}
    for s in srcs:
        by_rel.setdefault(s.relationship_id, []).append(s)
    ent_by_id = {e.id: e for e in entities}
    degree: dict[uuid.UUID, int] = {}
    for r in rels:
        if r.source_entity_id in ent_by_id and r.target_entity_id in ent_by_id:
            degree[r.source_entity_id] = degree.get(r.source_entity_id, 0) + 1
            degree[r.target_entity_id] = degree.get(r.target_entity_id, 0) + 1
    edge_out = [
        _relationship_out(r, ent_by_id[r.source_entity_id], ent_by_id[r.target_entity_id], by_rel.get(r.id, []))
        for r in rels
        if r.source_entity_id in ent_by_id and r.target_entity_id in ent_by_id
    ]
    ent_out = [_entity_out(e, degree.get(e.id, 0)) for e in entities]
    if q:
        needle = q.strip().lower()
        ent_out = [e for e in ent_out if needle in e["canonical_name"] or needle in e["description"].lower()]
    return {
        "entities": ent_out[:limit],
        "relationships": edge_out[:limit],
        "stats": {"entity_count": len(ent_out), "relationship_count": len(edge_out),
                  "provenance_count": len(srcs)},
    }


async def graph_context_for_query(db: AsyncSession, user_id: uuid.UUID, query: str, limit: int = 4) -> list[str]:
    """Return short, provenance-backed triple statements relevant to a chat question."""
    q_tokens = tokenize(query)
    if not q_tokens:
        return []
    snapshot = await get_graph_snapshot(db, user_id, limit=200)
    hits: list[tuple[float, str]] = []
    for r in snapshot["relationships"]:
        tokens = tokenize(f"{r['source_name']} {r['relation']} {r['target_name']}")
        overlap = len(q_tokens & tokens)
        if overlap >= 1:
            score = overlap / max(1, len(q_tokens)) + 0.05 * r["confidence"]
            hits.append((score, f"- {r['source_name']} —{r['relation']}→ {r['target_name']} (confidence {r['confidence']:.2f})"))
    hits.sort(key=lambda x: x[0], reverse=True)
    return [text for _, text in hits[:limit]]


async def merge_entities(db: AsyncSession, user_id: uuid.UUID, source_id: uuid.UUID, target_id: uuid.UUID) -> dict:
    if source_id == target_id:
        raise ValueError("Cannot merge an entity into itself")
    rows = (await db.execute(
        select(GraphEntity).where(
            GraphEntity.id.in_([source_id, target_id]),
            GraphEntity.user_id == user_id,
            GraphEntity.merged_into_id.is_(None),
        )
    )).scalars().all()
    by_id = {r.id: r for r in rows}
    if source_id not in by_id or target_id not in by_id:
        raise LookupError("Entity not found")
    src, dst = by_id[source_id], by_id[target_id]
    # Redirect active edges from src to dst, keeping provenance intact
    rels = (await db.execute(
        select(GraphRelationship).where(
            GraphRelationship.user_id == user_id,
            or_(GraphRelationship.source_entity_id == source_id, GraphRelationship.target_entity_id == source_id),
            GraphRelationship.status == "active",
        )
    )).scalars().all()
    # Existing active edges incident to the target: redirecting a src edge that
    # would produce the same (source, target, relation) triple violates the
    # unique partial index, so deactivate the redundant edge instead.
    target_edges = (await db.execute(
        select(GraphRelationship).where(
            GraphRelationship.user_id == user_id,
            or_(GraphRelationship.source_entity_id == target_id, GraphRelationship.target_entity_id == target_id),
            GraphRelationship.status == "active",
        )
    )).scalars().all()
    existing_keys = {
        (e.source_entity_id, e.target_entity_id, e.relation) for e in target_edges
    }
    moved = 0
    for r in rels:
        other = r.target_entity_id if r.source_entity_id == source_id else r.source_entity_id
        if other == target_id:
            r.status = "inactive"
            continue
        new_src = target_id if r.source_entity_id == source_id else r.source_entity_id
        new_dst = target_id if r.target_entity_id == source_id else r.target_entity_id
        key = (new_src, new_dst, r.relation)
        if key in existing_keys or new_src == new_dst:
            r.status = "inactive"
            continue
        existing_keys.add(key)
        r.source_entity_id = new_src
        r.target_entity_id = new_dst
        moved += 1
    aliases = list(dict.fromkeys([*(dst.aliases or []), src.name, *(src.aliases or [])]))
    dst.aliases = aliases[:30]
    src.merged_into_id = target_id
    await db.flush()
    return {"merged_entity_id": str(source_id), "into_entity_id": str(target_id), "relationships_moved": moved}


async def delete_relationship_soft(db: AsyncSession, user_id: uuid.UUID, relationship_id: uuid.UUID) -> bool:
    """Deactivate an edge without deleting its provenance history."""
    row = (await db.execute(
        select(GraphRelationship).where(
            GraphRelationship.id == relationship_id,
            GraphRelationship.user_id == user_id,
            GraphRelationship.status == "active",
        )
    )).scalar_one_or_none()
    if row is None:
        return False
    row.status = "inactive"
    await db.flush()
    return True
