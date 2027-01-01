"""Autonomous Research Agent service: plan, gather, verify, report, and storage."""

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
from app.services.retrieval_service import (
    RetrievedChunk,
    has_document_intent,
    is_general_knowledge_query,
    search_chunks,
)
from app.services.verification_service import verify_answer

# Optional web search
try:
    from tavily import TavilyClient
    _TAVILY_AVAILABLE = True
except Exception:  # pragma: no cover
    _TAVILY_AVAILABLE = False

def _tavily_client_from_settings() -> object | None:
    """Return a TavilyClient if API key is configured; else None."""
    tavily_key = settings.tavily_api_key.strip()
    if not tavily_key or not _TAVILY_AVAILABLE:
        return None
    return TavilyClient(api_key=tavily_key)


def _arxiv_query(topic: str, max_results: int = 5) -> list[dict]:
    """Search arXiv for papers matching the topic. Returns list of dicts with title, url, summary."""
    import httpx
    base_url = "http://export.arxiv.org/api/query"
    query = f"all:{topic}"
    params = {
        "search_query": query,
        "start": 0,
        "max_results": max_results,
    }
    try:
        resp = httpx.get(base_url, params=params, timeout=15.0)
        resp.raise_for_status()
        from xml.etree import ElementTree
        root = ElementTree.fromstring(resp.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall(".//atom:entry", ns) or root.findall(".//entry")
        results = []
        for entry in entries:
            title_elem = entry.find("atom:title", ns)
            title = (title_elem.text or "").strip() if title_elem is not None else ""
            id_elem = entry.find("atom:id", ns)
            paper_id = (id_elem.text or "").strip() if id_elem is not None else ""
            summary_elem = entry.find("atom:summary", ns)
            summary = (summary_elem.text or "").strip() if summary_elem is not None else ""
            results.append({
                "title": title,
                "id": paper_id,
                "summary": summary,
                "url": f"https://arxiv.org/abs/{paper_id}" if paper_id else "",
            })
        return results
    except Exception:  # pragma: no cover
        return []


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
        doc_intent = has_document_intent(question)
        skip_documents = (
            not owned_doc_ids
            and not doc_intent
            and is_general_knowledge_query(question)
        )
        page_counts: dict[tuple[str, int], int] = {}
        tavily = _tavily_client_from_settings()
        arxiv_results: list[dict] = []

        for step, q in enumerate(queries, start=1):
            if skip_documents:
                await log("grounding", {"decision": "general_knowledge"}, "ok",
                          "General concept question; skipped document retrieval.", time.perf_counter())
                break
            if tool_calls >= cap_tools:
                gaps.append("Stopped: research tool-call limit reached.")
                break
            t0 = time.perf_counter()
            try:
                chunks = await search_chunks(
                    db, user.id, q, mode="hybrid", top_k=5,
                    document_ids=owned_doc_ids or None,
                    relevance_filter=False if (owned_doc_ids or doc_intent) else True,
                )
                tool_calls += 1
                added = 0
                for c in chunks:
                    if c.chunk_id in seen:
                        continue
                    seen.add(c.chunk_id)
                    c = type(c)(**{**c.__dict__, "text": screen_untrusted_text(c.text).sanitized_text})
                    gathered.append(c)
                    page_key = (c.document_id, c.page_number)
                    if page_counts.get(page_key, 0) >= 2:
                        continue
                    seen.add(c.chunk_id)
                    page_counts[page_key] = page_counts.get(page_key, 0) + 1
                    added += 1
                await log("hybrid_search", {"step": step, "query": q}, "ok",
                          f"Found {len(chunks)} passage(s), {added} new", t0)
            except Exception as exc:  # noqa: BLE001
                tool_calls += 1
                await log("hybrid_search", {"step": step, "query": q}, "error", str(exc), t0)

        if not any(isinstance(c, RetrievedChunk) for c in gathered) and not skip_documents:
            gaps.append("No relevant passages were found in the selected documents.")

        # Optional web research for general knowledge questions
        # (no approval needed when user explicitly runs Research Agent on a general topic).
        if skip_documents and tavily is not None:
            try:
                search_query = " ".join(q for q in q.split() if len(q) > 2)[:500]
                tv_result = tavily.search(query=search_query, max_results=5)
                for item in tv_result.get("results", []):
                    gathered.append({
                        "chunk_id": f"web:{item.get('url', 'unknown')}",
                        "document_id": "web",
                        "filename": item.get("title", "Web Search"),
                        "page_number": 0,
                        "text": item.get("content", "")[:1600],
                        "score": 0.6,
                        "tool": "tavily_search",
                    })
                await log("web_search", {"source": "tavily", "query": search_query[:120]},
                          "ok", f"Fetched {len(tv_result.get('results', []))} Tavily passage(s)", time.perf_counter())
            except Exception as exc:  # noqa: BLE001
                await log("web_search", {"source": "tavily", "query": search_query[:120]},
                          "error", str(exc), time.perf_counter())
                arxiv_results = _arxiv_query(question[:200])
                for item in arxiv_results[:3]:
                    gathered.append({
                        "chunk_id": f"arxiv:{item.get('id', 'unknown')}",
                        "document_id": "arxiv",
                        "filename": f"arXiv: {item.get('title', 'Unknown')}",
                        "page_number": 0,
                        "text": item.get("summary", "")[:1600],
                        "score": 0.6,
                        "tool": "arxiv_search",
                    })
                await log("web_search", {"source": "arxiv", "query": question[:120]},
                          "ok", f"Fetched {len(arxiv_results)} arXiv passage(s)", time.perf_counter())
        elif skip_documents:
            # Fall back to arXiv if Tavily not available
            arxiv_results = _arxiv_query(question[:200])
            for item in arxiv_results[:3]:
                gathered.append({
                    "chunk_id": f"arxiv:{item.get('id', 'unknown')}",
                    "document_id": "arxiv",
                    "filename": f"arXiv: {item.get('title', 'Unknown')}",
                    "page_number": 0,
                    "text": item.get("summary", "")[:1600],
                    "score": 0.6,
                    "tool": "arxiv_search",
                })
            await log("web_search", {"source": "arxiv", "query": question[:120]},
                      "ok", f"Fetched {len(arxiv_results)} arXiv passage(s)", time.perf_counter())

        # Keep existing include_web / Wikipedia flow for backward compatibility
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

    if not doc_chunks and not web_items:
        gaps.append(
            "No relevant document evidence was used for this question. "
            "Any general-knowledge statements below come from the model, not from your uploaded files."
        )

    answer = ""
    synthesis_mode = "extractive"
    if llm_service.is_configured():
        if evidence_lines:
            prompt = (
                f"Research question: {question}\n\n"
                "Write a research report in Markdown with sections: Executive summary, Findings, "
                "Gaps / limitations, and Sources. Cite document evidence as [n] immediately after each "
                "document-grounded claim. If the question is a general concept question not actually "
                "covered by the evidence, answer that part from general knowledge WITHOUT citations and "
                "say clearly that no uploaded document supported it. Never invent citations.\n\n"
                f"Evidence:\n{chr(10).join(evidence_lines[:12])}"
            )
            system = (
                "You are a careful research assistant. Ground document claims strictly in the provided "
                "evidence; answer general concept questions honestly without fabricating source citations."
            )
        else:
            prompt = (
                f"Research question: {question}\n\n"
                "Write a clear research report in Markdown with sections: Executive summary, Findings, "
                "Gaps / limitations, and Sources. No document evidence was provided, so answer from "
                "general knowledge only. Use 'Sources: None (general model knowledge)' and do NOT "
                "invent file names, page numbers, or [n] citations."
            )
            system = (
                "You are a careful research assistant. Answer from general knowledge without claiming "
                "documentary evidence or inventing citations."
            )
        try:
            res = await llm_service.complete(
                prompt,
                system=system,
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
            lines.append(
                "No relevant passages were found in your uploaded documents. "
                "Configure an LLM key for a general-knowledge answer, or upload documents on this topic."
            )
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