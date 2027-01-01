"""Autonomous Research Agent service: plan, gather, verify, report, and store."""

import asyncio
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.observability import screen_untrusted_text
from app.models import AgentExecution, Document, ResearchReport, User
from app.services.chat_service import build_citations_and_context
from app.services.llm_service import LLMError, llm_service
from app.services.retrieval_service import search_chunks
from app.services.verification_service import verify_answer


def _safe_queries(question: str) -> list[str]:
    q = " ".join(question.split())
    words = [w.strip(".,?:;\"'()[]") for w in q.replace("\n", " ").split() if len(w) > 3]
    queries = [q]
    if len(words) >= 4:
        queries.append(" ".join(words[:6]))
        queries.append(" ".join(words[-6:]))
    # de-dupe
    seen = set()
    out = []
    for item in queries:
        k = item.lower()
        if k and k not in seen:
            out.append(item[:400])
            seen.add(k)
    return out[: max(1, min(6, settings.research_max_steps))]


async def _owned_document_ids(db: AsyncSession, user_id: uuid.UUID, ids: list[str]) -> list[str]:
    parsed: list[uuid.UUID] = []
    for raw in ids or []:
        try:
            parsed.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not parsed:
        return []
    rows = (await db.execute(
        select(Document.id).where(
            Document.user_id == user_id,
            Document.deleted_at.is_(None),
            Document.id.in_(parsed),
        )
    )).scalars().all()
    return [str(r) for r in rows]


def _extract_text(text: str) -> str:
    return " ".join((text or "").split())[:1200]


async def run_research(
    db: AsyncSession,
    user: User,
    question: str,
    *,
    document_ids: list[str] | None = None,
    include_web: bool = False,
    web_approved: bool = False,
    max_steps: int | None = None,
) -> dict:
    started = time.perf_counter()
    owned_doc_ids = await _owned_document_ids(db, user.id, document_ids or [])
    cap_steps = max(1, min(int(max_steps or settings.research_max_steps), settings.research_max_steps))
    cap_tools = max(1, settings.research_max_tool_calls)
    timeout_s = max(10.0, float(settings.research_timeout_seconds))

    execution = AgentExecution(
        user_id=user.id,
        agent_name="autonomous_research",
        input_data={
            "question": question,
            "document_ids": owned_doc_ids,
            "include_web": include_web,
            "web_approved": web_approved,
            "max_steps": cap_steps,
        },
        status="running",
        started_at=datetime.now(UTC),
    )
    db.add(execution)
    await db.commit()
    await db.refresh(execution)

    tool_logs: list[dict] = []
    gathered = []
    seen = set()
    queries = _safe_queries(question)[:cap_steps]
    gaps: list[str] = []
    cancelled_reason = None

    async def log(tool: str, args: dict, status: str, result_summary: str, t0: float):
        tool_logs.append({
            "tool": tool,
            "args": args,
            "status": status,
            "result_summary": result_summary[:500],
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
            "timestamp": datetime.now(UTC).isoformat(),
        })

    async def _run() -> None:
        nonlocal cancelled_reason
        tool_calls = 0
        for step, q in enumerate(queries, start=1):
            if tool_calls >= cap_tools:
                gaps.append("Stopped: research tool-call limit reached.")
                break
            t0 = time.perf_counter()
            try:
                chunks = await search_chunks(
                    db, user.id, q, mode="hybrid", top_k=5,
                    document_ids=owned_doc_ids or None,
                )
                tool_calls += 1
                added = 0
                for c in chunks:
                    if c.chunk_id in seen:
                        continue
                    seen.add(c.chunk_id)
                    c = type(c)(**{**c.__dict__, "text": screen_untrusted_text(c.text).sanitized_text})
                    gathered.append(c)
                    added += 1
                await log("hybrid_search", {"step": step, "query": q}, "ok",
                          f"Found {len(chunks)} passage(s), {added} new", t0)
            except Exception as exc:  # noqa: BLE001
                tool_calls += 1
                await log("hybrid_search", {"step": step, "query": q}, "error", str(exc), t0)

        if not gathered:
            gaps.append("No relevant passages were found in the selected documents.")

        # Optional web research (approval-gated, no paid dependency)
        if include_web:
            if not web_approved:
                cancelled_reason = "awaiting_approval"
                await log("web_search", {"query": question[:120]}, "awaiting_approval",
                          "External web lookup requires explicit approval.", time.perf_counter())
                if not settings.web_research_enabled:
                    gaps.append("Web research is also disabled by configuration (WEB_RESEARCH_ENABLED is false).")
            elif not settings.web_research_enabled:
                gaps.append("Web research was requested but is disabled by configuration.")
                await log("web_search", {"query": question[:120]}, "blocked", "WEB_RESEARCH_ENABLED is false", time.perf_counter())
            elif tool_calls < cap_tools:
                t0 = time.perf_counter()
                try:
                    from app.agents.graph import node_web_search

                    state = {"task": question, "tool_logs": [], "findings": []}
                    result = await node_web_search(state)
                    for f in result.get("findings", []):
                        # web findings are dicts; convert to citation-like source later
                        gathered.append(f)
                    await log("web_search", {"source": "wikipedia", "query": question[:120]},
                              "ok", f"Fetched {len(result.get('findings', []))} external passage(s)", t0)
                except Exception as exc:  # noqa: BLE001
                    await log("web_search", {"source": "wikipedia"}, "error", str(exc), t0)

    try:
        await asyncio.wait_for(_run(), timeout=timeout_s)
    except TimeoutError:
        gaps.append(f"Research timed out after {int(timeout_s)} seconds; returning partial findings.")
        await log("guard", {"timeout_seconds": timeout_s}, "timeout", "Research timeout reached", time.perf_counter())

    # Separate real RetrievedChunk objects from web dicts
    from app.services.retrieval_service import RetrievedChunk

    doc_chunks = [c for c in gathered if isinstance(c, RetrievedChunk)]
    web_items = [c for c in gathered if isinstance(c, dict)]
    context_text, citations = build_citations_and_context(doc_chunks[:12])

    evidence_lines = []
    for citation, chunk in zip(citations[:10], doc_chunks, strict=False):
        evidence_lines.append(
            f"[{citation['index']}] **{chunk.filename} (p. {chunk.page_number}):** {_extract_text(chunk.text)}"
        )
    for w in web_items[:5]:
        evidence_lines.append(f"[web] {w.get('filename', 'Web')}: {_extract_text(w.get('text', ''))}")

    answer = ""
    synthesis_mode = "extractive"
    if llm_service.is_configured() and doc_chunks:
        prompt = (
            f"Research question: {question}\n\n"
            "Write a grounded research report in Markdown with sections: Executive summary, Findings, "
            "Gaps / limitations, and Sources. Cite document evidence as [n]. "
            "Do not invent facts not supported by evidence.\n\n"
            f"Evidence:\n{chr(10).join(evidence_lines[:12])}"
        )
        try:
            res = await llm_service.complete(
                prompt,
                system="You are a careful research assistant. Ground claims in provided evidence only.",
                max_tokens=1400,
                timeout_override=min(45.0, timeout_s),
            )
            answer = res.text
            synthesis_mode = res.provider
        except LLMError as exc:
            gaps.append(f"LLM synthesis unavailable: {exc}")
    if not answer:
        lines = ["# Research report\n\n## Executive summary", f"Research question: {question}\n"]
        if evidence_lines:
            lines.append("## Findings\n")
            for line in evidence_lines[:8]:
                lines.append(f"- {line}\n")
        else:
            lines.append("No grounded findings were available.")
        lines.append("\n## Gaps / limitations")
        lines.extend([f"- {g}" for g in (gaps or ["No major gaps detected beyond source coverage."])])
        answer = "\n".join(lines)

    verification = verify_answer(answer, doc_chunks[:12], citations)
    status = "completed"
    if cancelled_reason == "awaiting_approval":
        status = "awaiting_approval"
    elif time.perf_counter() - started >= timeout_s:
        status = "partial"

    report = ResearchReport(
        user_id=user.id,
        execution_id=execution.id,
        question=question,
        markdown=answer,
        sections=[
            {"name": "Findings", "count": len(doc_chunks)},
            {"name": "Web sources", "count": len(web_items)},
        ],
        gaps=gaps,
        sources=[{"type": "document", "chunk_id": c.chunk_id, "filename": c.filename, "page_number": c.page_number} for c in doc_chunks[:20]]
        + [{"type": "web", "title": w.get("filename"), "url": w.get("url")} for w in web_items[:10]],
        citations=citations,
        language="hi" if any("\u0900" <= ch <= "\u097F" for ch in question[:500]) else "en",
    )
    db.add(report)

    execution.status = status
    execution.tool_logs = tool_logs
    execution.output_data = {
        "report_id": str(report.id),
        "question": question,
        "synthesis_mode": synthesis_mode,
        "citations": citations,
        "verification": verification.to_dict(),
        "gaps": gaps,
        "source_count": len(doc_chunks) + len(web_items),
        "web_approval_required": cancelled_reason == "awaiting_approval",
    }
    execution.error_message = None
    execution.finished_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(report)
    await db.refresh(execution)
    return {
        "execution": execution,
        "report": {
            "id": str(report.id),
            "question": report.question,
            "markdown": report.markdown,
            "sections": report.sections,
            "gaps": report.gaps,
            "sources": report.sources,
            "citations": report.citations,
            "verification": verification.to_dict(),
            "created_at": report.created_at.isoformat(),
        },
    }
