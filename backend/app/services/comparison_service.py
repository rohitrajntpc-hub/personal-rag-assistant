"""Document intelligence: multi-document comparison, fact extraction and citations."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.observability import screen_untrusted_text
from app.core.text_utils import (
    contradiction_score,
    date_facts,
    keyword_overlap,
    numeric_facts,
    sentences,
    tokenize,
)
from app.models import Document, DocumentChunk, DocumentComparison


async def _document_chunks(
    db: AsyncSession, user_id: uuid.UUID, doc_ids: list[uuid.UUID], per_doc: int = 30
) -> dict[str, list[DocumentChunk]]:
    rows = (
        await db.execute(
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                Document.user_id == user_id,
                Document.deleted_at.is_(None),
                DocumentChunk.document_id.in_(doc_ids),
            )
            .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
        )
    ).all()
    by_doc: dict[str, list[DocumentChunk]] = {}
    for chunk, _doc in rows:
        lst = by_doc.setdefault(str(chunk.document_id), [])
        if len(lst) < per_doc:
            lst.append(chunk)
    return by_doc


def _collect_statements(by_doc: dict[str, list[DocumentChunk]], filenames: dict[str, str]):
    statements: list[dict] = []
    for doc_id, chunks in by_doc.items():
        for chunk in chunks:
            safe = screen_untrusted_text(chunk.text).sanitized_text
            for sent in sentences(safe, min_len=22, max_len=420):
                statements.append({
                    "document_id": doc_id,
                    "filename": filenames[doc_id],
                    "page_number": chunk.page_number,
                    "chunk_id": str(chunk.id),
                    "text": sent,
                    "numbers": numeric_facts(sent),
                    "dates": date_facts(sent),
                    "tokens": tokenize(sent),
                })
    return statements[:240]


async def compare_documents(
    db: AsyncSession,
    user_id: uuid.UUID,
    document_ids: list[str],
    *,
    title: str = "",
) -> DocumentComparison:
    parsed: list[uuid.UUID] = []
    for raw in document_ids:
        try:
            parsed.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    parsed = list(dict.fromkeys(parsed))
    if len(parsed) < 2 or len(parsed) > 5:
        raise ValueError("Select between 2 and 5 documents to compare")

    docs = (
        await db.execute(
            select(Document).where(
                Document.user_id == user_id,
                Document.deleted_at.is_(None),
                Document.id.in_(parsed),
            )
        )
    ).scalars().all()
    if len(docs) < 2:
        raise ValueError("At least two owned, ready documents are required")
    filenames = {str(d.id): d.filename for d in docs}

    by_doc = await _document_chunks(db, user_id, parsed)
    if sum(len(v) for v in by_doc.values()) < 2:
        raise ValueError("The selected documents do not contain indexed text yet")

    statements = _collect_statements(by_doc, filenames)
    citations = [
        {
            "index": i + 1,
            "document_id": s["document_id"],
            "filename": s["filename"],
            "page_number": s["page_number"],
            "chunk_id": s["chunk_id"],
            "snippet": s["text"][:280],
        }
        for i, s in enumerate(statements[:40])
    ]
    cite_index = {c["chunk_id"] + "|" + c["snippet"]: c["index"] for c in citations}

    def cite(s: dict) -> str:
        return f"[{cite_index.get(s['chunk_id'] + '|' + s['text'][:280], '?')}]"

    similarities: list[dict] = []
    differences: list[dict] = []
    contradictions: list[dict] = []
    facts: list[dict] = []

    # Pairwise similarity / contradiction over substantive statements
    for i in range(len(statements)):
        a = statements[i]
        if a["numbers"] or a["dates"]:
            facts.append({
                "text": a["text"],
                "numbers": a["numbers"],
                "dates": a["dates"],
                "document_id": a["document_id"],
                "filename": a["filename"],
                "page_number": a["page_number"],
                "citation": cite(a),
            })
        for j in range(i + 1, len(statements)):
            b = statements[j]
            if a["document_id"] == b["document_id"]:
                continue
            ov = keyword_overlap(a["text"], b["text"])
            if ov >= 0.28 and len(similarities) < 30:
                similarities.append({
                    "score": round(ov, 3),
                    "left": {"text": a["text"], "filename": a["filename"], "page_number": a["page_number"], "citation": cite(a)},
                    "right": {"text": b["text"], "filename": b["filename"], "page_number": b["page_number"], "citation": cite(b)},
                })
            cs = contradiction_score(a["text"], b["text"])
            if cs >= 0.35 and len(contradictions) < 20:
                contradictions.append({
                    "score": cs,
                    "left": {"text": a["text"], "filename": a["filename"], "page_number": a["page_number"], "citation": cite(a)},
                    "right": {"text": b["text"], "filename": b["filename"], "page_number": b["page_number"], "citation": cite(b)},
                })

    similarities.sort(key=lambda x: x["score"], reverse=True)
    contradictions.sort(key=lambda x: x["score"], reverse=True)

    # Distinctive statements per document (low overlap with all other documents)
    for doc_id, fname in filenames.items():
        own = [s for s in statements if s["document_id"] == doc_id]
        others = [s for s in statements if s["document_id"] != doc_id]
        scored = []
        for s in own:
            max_ov = max((keyword_overlap(s["text"], o["text"]) for o in others), default=0.0)
            score = len(s["tokens"]) * (1.0 - max_ov) + 2 * (len(s["numbers"]) + len(s["dates"]))
            scored.append((score, s))
        scored.sort(key=lambda x: x[0], reverse=True)
        for _, s in scored[:8]:
            differences.append({
                "filename": fname,
                "document_id": doc_id,
                "page_number": s["page_number"],
                "text": s["text"],
                "citation": cite(s),
            })

    lines = [
        f"# Document comparison: {title or ' vs '.join(filenames.values())}",
        "",
        "## Similarities",
    ]
    lines.extend(
        [f"- {x['left']['citation']} {x['left']['text']} ↔ {x['right']['citation']} {x['right']['text']}" for x in similarities[:8]]
        or ["- No substantial overlapping statements detected."]
    )
    lines.append("\n## Differences")
    lines.extend([f"- {d['citation']} ({d['filename']} p.{d['page_number']}): {d['text']}" for d in differences[:12]])
    lines.append("\n## Potential contradictions")
    lines.extend(
        [f"- {x['left']['citation']} {x['left']['text']} vs {x['right']['citation']} {x['right']['text']}" for x in contradictions[:8]]
        or ["- No high-confidence contradictions detected."]
    )
    lines.append("\n## Extracted facts")
    lines.extend([f"- {f['citation']} {f['text']}" for f in facts[:12]] or ["- No numeric or dated facts detected."])
    lines.append("\n## Sources")
    lines.extend([f"- [{c['index']}] {c['filename']} p.{c['page_number']}" for c in citations[:40]])

    row = DocumentComparison(
        user_id=user_id,
        title=(title or " vs ".join(filenames.values()))[:250],
        document_ids=[str(d) for d in parsed],
        markdown="\n".join(lines),
        similarities=similarities[:30],
        differences=differences[:40],
        contradictions=contradictions[:20],
        facts=facts[:40],
        citations=citations,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row
