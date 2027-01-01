"""Source Verification Engine: claim-to-passage grounding, unsupported claims,
cross-document conflicts, evidence coverage and retrieval confidence."""

import re
import unicodedata
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.text_utils import (
    TERM_ALIASES,
    contradiction_score,
    date_facts,
    extract_claim_sentences,
    sentences,
    tokenize,
)
from app.models import AnswerVerification
from app.services.retrieval_service import RetrievedChunk, make_snippet, search_chunks


@dataclass
class VerificationReport:
    claims: list[dict] = field(default_factory=list)
    coverage_score: float = 0.0
    retrieval_confidence: float = 0.0
    unsupported: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    information_unavailable: bool = False
    summary: str = ""

    def to_dict(self) -> dict:
        return {
            "claims": self.claims,
            "coverage_score": self.coverage_score,
            "retrieval_confidence": self.retrieval_confidence,
            "unsupported": self.unsupported,
            "conflicts": self.conflicts,
            "evidence": self.evidence,
            "information_unavailable": self.information_unavailable,
            "summary": self.summary,
        }


_CITATION_RE = re.compile(r"\[(\d{1,2})\]|【(\d{1,2})】")
_AFTER_SENTENCE_RE = re.compile(r"([.!?।])([ \t]*(?:(?:\[\d{1,2}\]|【\d{1,2}】)[ \t]*)+)")
_EXTRACTIVE_HEADER = re.compile(r"^(?:-\s+)?(\[\d{1,2}\])\s+\*\*[^\n]+?\(p\. \d+\):\*\*\s+")
_NUMBER_RE = re.compile(
    r"(?<![\d.])([+-]?\d+(?:[.,]\d+)*)(?!\d|\.\d)"
    r"(?:[ \t]*(%|percent|प्रतिशत|mb|gb|minutes?|hours?|days?|weeks?|years?|"
    r"मिनट|घंट[ेा]|दिन|सप्ताह|साल|वर्ष)(?![\w\u0900-\u097f]))?",
    re.I,
)
_UNITS = {
    "%": "percent", "प्रतिशत": "percent", "मिनट": "minute", "घंटा": "hour", "घंटे": "hour",
    "दिन": "day", "सप्ताह": "week", "साल": "year", "वर्ष": "year",
}


def _claims_with_sources(answer: str) -> list[tuple[str, set[int]]]:
    claims = []
    for block in answer.split("\n\n"):
        header = _EXTRACTIVE_HEADER.match(block.strip())
        text = block.strip()
        inherited = set()
        if header:
            inherited = {int(header[1][1:-1])}
            text = text[header.end():]
        text = _AFTER_SENTENCE_RE.sub(lambda m: f" {m[2].strip()}{m[1]} ", text)
        for sentence in sentences(text, min_len=12):
            sources = {int(left or right) for left, right in _CITATION_RE.findall(sentence)} or inherited
            claim = _CITATION_RE.sub("", sentence).strip(" #>*-")
            claim = re.sub(r"\*+", "", claim).strip()
            if len(tokenize(claim)) >= 3 and not claim.lower().startswith(("http", "no llm api key", "source:", "sources:", "स्रोत:")):
                claims.append((claim, sources))
    return claims[:12]


def _quantities(text: str) -> set[tuple[str, str]]:
    value = unicodedata.normalize("NFKC", text)
    digits = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in value)
    return {
        (
            re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", number).lstrip("+"),
            _UNITS.get(unit.casefold(), unit.casefold().removesuffix("s")),
        )
        for number, unit in _NUMBER_RE.findall(digits)
    }


def _evidence_terms(text: str) -> set[str]:
    return {TERM_ALIASES.get(term, (term,))[0] for term in tokenize(text)}


def _dates(text: str) -> set[str]:
    return {date.casefold().replace(",", "") for date in date_facts(text)}


def _ground_claim(claim: str, retrieved: list[RetrievedChunk]) -> dict:
    claim_numbers = _quantities(claim)
    claim_terms = _evidence_terms(claim)
    claim_dates = _dates(claim)
    best: tuple[float, RetrievedChunk | None, float] = (0.0, None, 0.0)
    for item in retrieved:
        passage_terms = _evidence_terms(item.text)
        overlap = len(claim_terms & passage_terms) / max(1, len(claim_terms | passage_terms))
        available = _quantities(item.text)
        if overlap <= 0.0 or any(
            not any(number == candidate and (not unit or unit == actual_unit) for candidate, actual_unit in available)
            for number, unit in claim_numbers
        ) or not claim_dates <= _dates(item.text):
            continue
        # A long page may contain supporting words and substantial unrelated text.
        # Require the claim to have coverage even when the source passage is large.
        coverage = len(claim_terms & passage_terms) / max(1, len(claim_terms))
        score = max(overlap, coverage * 0.5)
        if score > best[0]:
            best = (score, item, overlap)
    score, item, raw_overlap = best
    supported = item is not None and score >= 0.20
    if not supported:
        return {
            "text": claim,
            "supported": False,
            "overlap_score": round(max(score, raw_overlap), 3),
            "evidence": None,
        }
    assert item is not None
    ev = {
        "document_id": item.document_id,
        "filename": item.filename,
        "page_number": item.page_number,
        "chunk_id": item.chunk_id,
        "snippet": make_snippet(item.text, "", max_len=320, highlight=False),
        "score": round(score, 3),
    }
    return {"text": claim, "supported": True, "overlap_score": round(score, 3), "evidence": ev}


def _detect_conflicts(retrieved: list[RetrievedChunk]) -> list[dict]:
    conflicts: list[dict] = []
    pairs = [(a, b) for i, a in enumerate(retrieved[:8]) for b in retrieved[i + 1:8]]
    for a, b in pairs:
        best_score, sa, sb = 0.0, "", ""
        for ca in extract_claim_sentences(a.text, limit=4):
            for cb in extract_claim_sentences(b.text, limit=4):
                s = contradiction_score(ca, cb)
                if s > best_score:
                    best_score, sa, sb = s, ca, cb
        if best_score >= 0.45:
            conflicts.append({
                "score": round(best_score, 3),
                "statement_a": sa,
                "statement_b": sb,
                "source_a": {
                    "document_id": a.document_id, "filename": a.filename,
                    "page_number": a.page_number, "chunk_id": a.chunk_id,
                    "snippet": make_snippet(a.text, "", max_len=240, highlight=False),
                },
                "source_b": {
                    "document_id": b.document_id, "filename": b.filename,
                    "page_number": b.page_number, "chunk_id": b.chunk_id,
                    "snippet": make_snippet(b.text, "", max_len=240, highlight=False),
                },
            })
    return conflicts[:5]


def verify_answer(
    answer: str,
    retrieved: list[RetrievedChunk],
    citations: list[dict] | None = None,
) -> VerificationReport:
    """Verify factual claims strictly against retrieved passages. Never fabricates evidence."""
    passages_by_id = {item.chunk_id: item for item in retrieved}
    selected = {
        citation["index"]: passages_by_id[citation["chunk_id"]]
        for citation in citations or []
        if citation.get("chunk_id") in passages_by_id
    }
    claims = []
    for claim, markers in _claims_with_sources(answer):
        evidence = retrieved if citations is None else [selected[i] for i in sorted(markers) if i in selected]
        claims.append(_ground_claim(claim, evidence))
    unsupported = [c for c in claims if not c["supported"]]
    conflicts = _detect_conflicts(retrieved)
    covered = len(claims) - len(unsupported)
    coverage = round(covered / len(claims), 3) if claims else 0.0
    scores = sorted([max(0.0, min(1.0, r.score)) for r in retrieved[:6]], reverse=True)
    confidence = round(sum(scores) / len(scores), 3) if scores else 0.0
    unavailable = not retrieved
    if unavailable:
        summary = "No relevant document passages were retrieved; this answer cannot be source-verified."
    elif conflicts:
        summary = (
            f"{covered}/{len(claims)} claims grounded in {len(retrieved)} passage(s); "
            f"{len(conflicts)} possible conflict(s) between sources."
        )
    else:
        summary = f"{covered}/{len(claims)} claims grounded in {len(retrieved)} passage(s)."
    return VerificationReport(
        claims=claims,
        coverage_score=coverage,
        retrieval_confidence=confidence,
        unsupported=unsupported,
        conflicts=conflicts,
        evidence=[c["evidence"] for c in claims if c["evidence"]],
        information_unavailable=unavailable,
        summary=summary,
    )


async def store_verification(
    db: AsyncSession, user_id: uuid.UUID, message_id: uuid.UUID, report: VerificationReport
) -> AnswerVerification:
    existing = await db.execute(
        select(AnswerVerification).where(AnswerVerification.message_id == message_id)
    )
    row = existing.scalar_one_or_none()
    data = {
        "claims": report.claims,
        "coverage_score": report.coverage_score,
        "retrieval_confidence": report.retrieval_confidence,
        "unsupported": report.unsupported,
        "conflicts": report.conflicts,
        "evidence": report.evidence,
    }
    if row is None:
        row = AnswerVerification(user_id=user_id, message_id=message_id, **data)
        db.add(row)
    else:
        for k, v in data.items():
            setattr(row, k, v)
    await db.flush()
    return row


def verification_out(row: AnswerVerification) -> dict:
    return {
        "id": str(row.id),
        "message_id": str(row.message_id),
        "claims": row.claims,
        "coverage_score": row.coverage_score,
        "retrieval_confidence": row.retrieval_confidence,
        "unsupported": row.unsupported,
        "conflicts": row.conflicts,
        "evidence": row.evidence,
        "information_unavailable": not row.evidence,
        "created_at": row.created_at.isoformat(),
    }


async def verify_against_documents(
    db: AsyncSession, user_id: uuid.UUID, question: str, answer: str,
    document_ids: list[str] | None = None,
) -> VerificationReport:
    retrieved = await search_chunks(
        db, user_id, question or answer, mode="hybrid", top_k=8,
        document_ids=document_ids or None,
    )
    return verify_answer(answer, retrieved)
