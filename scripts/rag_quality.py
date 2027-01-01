"""Run 50 labeled retrieval cases, PDF profiling and controlled SSE timing."""

import argparse
import asyncio
import json
import math
import statistics
import sys
import textwrap
import time
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import fitz
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def pdf_bytes(pages):
    with fitz.open() as doc:
        for body in pages:
            page = doc.new_page()
            lines = "\n".join(textwrap.wrap(body, 94))
            if page.insert_textbox((48, 48, 550, 785), lines, fontsize=10) < 0:
                raise ValueError("Benchmark text did not fit its expected page")
        return doc.tobytes()


def timing(samples):
    ordered = sorted(samples)
    return {
        "samples": len(ordered),
        "median_ms": round(statistics.median(ordered), 1),
        "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 1),
    }


def parse_events(response):
    packets = defaultdict(list)
    for packet in response.text.split("\n\n"):
        if packet.startswith("event: ") and "\ndata: " in packet:
            name, data = packet[7:].split("\ndata: ", 1)
            packets[name].append(json.loads(data))
    return packets


def normalized(value):
    return " ".join(value.casefold().split())


async def upload_corpus(client, dataset):
    from app.services.ingestion_service import process_document

    ids = {}
    for filename, pages in dataset["documents"].items():
        pdf = filename.endswith(".pdf")
        content = pdf_bytes(pages) if pdf else "\n\n".join(pages).encode()
        mime = "application/pdf" if pdf else "text/plain"
        with patch("app.api.documents.schedule_ingestion"):
            response = await client.post("/api/documents/upload", files={"file": (filename, content, mime)})
        response.raise_for_status()
        document_id = response.json()["id"]
        await process_document(document_id)
        detail = await client.get(f"/api/documents/{document_id}")
        assert detail.status_code == 200 and detail.json()["status"] == "ready", detail.text
        ids[filename] = document_id
    return ids


async def retrieval(client, dataset):
    by_language = defaultdict(lambda: [0, 0])
    rows = []
    for case_id, (language, question, document, page, expected) in enumerate(dataset["cases"], 1):
        if page is None:
            continue
        response = await client.get("/api/search", params={"q": question, "mode": "hybrid", "limit": 5})
        response.raise_for_status()
        rank = next((
            n for n, hit in enumerate(response.json()["results"], 1)
            if hit["filename"] == document and hit["page_number"] == page
            and normalized(expected) in normalized(hit["text"])
        ), None)
        by_language[language][1] += 1
        by_language[language][0] += int(rank is not None)
        rows.append({"id": case_id, "language": language, "rank": rank})
    return {
        "hits_at_5": sum(x[0] for x in by_language.values()),
        "answerable": len(rows),
        "by_language": dict(by_language),
        "cases": rows,
    }


async def live_citations(client, dataset, ids):
    numbered = set((1, 5, 9, 15, 28, 41))
    results = []
    previous_request = 0.0
    for case_id, (language, question, document, page, expected) in enumerate(dataset["cases"], 1):
        if page is not None and case_id not in numbered:
            continue
        await asyncio.sleep(max(0, 6.5 - (time.perf_counter() - previous_request)))
        previous_request = time.perf_counter()
        response = await client.post("/api/chat/stream", json={"message": question, "document_ids": [ids[document]]})
        response.raise_for_status()
        events = parse_events(response)
        assert events.get("done") and not events["error"], events
        done = events["done"][-1]
        answer = "".join(part["delta"] for part in events["token"])
        citations = events["citations"][-1] if events["citations"] else []
        results.append({
            "id": case_id, "language": language, "expected": expected,
            "expected_page": page, "answer": answer,
            "citations": [{k: c[k] for k in ("index", "filename", "page_number", "snippet")} for c in citations],
            "model": done["model"], "used_fallback": done.get("used_fallback"),
            "correct_page_present": any(c["filename"] == document and c["page_number"] == page for c in citations),
            "verification": events["verification"][-1] if events["verification"] else None,
        })
    return results


async def long_chat_speed(client, packet_times, user_id, ids):
    from app.db.base import AsyncSessionLocal
    from app.services.llm_service import LLMResult, llm_service

    summary_inputs = []
    prompt_sizes = []

    async def summarize(prompt, **kwargs):
        summary_inputs.append(len(prompt))
        await asyncio.sleep(0.22)
        return LLMResult("The conversation is about configuring the local project.", "groq", "benchmark")

    async def stream(messages, **kwargs):
        prompt_sizes.append(len(messages))

        async def events():
            await asyncio.sleep(0.035)
            yield {"type": "token", "text": "The development frontend runs on port 5173 [1]."}
            yield {"type": "meta", "provider": "groq", "model": "benchmark"}

        return events(), "groq", "benchmark", False

    conv_id = (await client.post("/api/conversations", json={"title": "Long QA profile"})).json()["id"]
    async with AsyncSessionLocal() as db:
        await db.execute(text("""
            INSERT INTO messages (id, conversation_id, user_id, role, content, citations, model, token_count, created_at)
            SELECT gen_random_uuid(), :conversation, :owner,
                   CASE WHEN n % 2 = 1 THEN 'user' ELSE 'assistant' END,
                   'Earlier turn ' || n || ': ' || repeat('Discussed local deployment and configuring the frontend. ', 22),
                   '[]'::jsonb, '', 300, now() - (181 - n) * interval '1 second'
            FROM generate_series(1, 180) n
        """), {"conversation": conv_id, "owner": user_id})
        await db.commit()
    samples = []
    with (
        patch.object(llm_service, "is_configured", return_value=True),
        patch.object(llm_service, "complete", side_effect=summarize),
        patch.object(llm_service, "stream_chat", side_effect=stream),
    ):
        for index in range(15):
            packet_times.clear()
            started = time.perf_counter()
            response = await client.post("/api/chat/stream", json={
                "message": "Which port serves the local frontend in the operations notes?",
                "conversation_id": conv_id, "document_ids": [ids["operations.pdf"]],
            })
            response.raise_for_status()
            assert parse_events(response)["done"], response.text
            if index > 2:
                samples.append((packet_times[0] - started) * 1000)
        from app.services.chat_service import drain_background_tasks
        await drain_background_tasks()
    return {**timing(samples), "summary_calls": len(summary_inputs), "max_prompt_messages": max(prompt_sizes)}


def pdf_speed(root):
    from app.services.chunking import chunk_pages
    from app.services.extraction import extract_pages

    words = (root / "docs" / "ARCHITECTURE_PLAN.md").read_text(encoding="utf-8").split()
    pages = [" ".join(words[(p * 150) % (len(words) - 150):][:150]) for p in range(100)]
    blob = pdf_bytes(pages)
    samples = []
    with TemporaryDirectory(prefix="rag-pdf-profile-") as directory:
        path = Path(directory) / "architecture-100p.pdf"
        path.write_bytes(blob)
        for index in range(10):
            started = time.perf_counter()
            chunks = chunk_pages(extract_pages(path, ".pdf"))
            assert chunks[-1].page_number == 100
            if index:
                samples.append((time.perf_counter() - started) * 1000)
    return {**timing(samples), "pages": 100, "bytes": len(blob), "chunks": len(chunks)}


async def main(args):
    from app.core.config import settings
    from app.main import app

    db_name = make_url(settings.database_url).database or ""
    if not db_name.startswith("rag_assistant_quality_"):
        raise SystemExit("Use an isolated rag_assistant_quality_* database for the benchmark.")
    dataset = json.loads(Path(__file__).with_name("rag_quality_cases.json").read_text(encoding="utf-8"))
    assert len(dataset["cases"]) == 50
    settings.memory_extraction_enabled = False
    packet_times = []

    async def observe(scope, receive, send):
        async def record(message):
            if (message["type"] == "http.response.body" and not packet_times
                    and b"event: token\n" in message.get("body", b"")):
                packet_times.append(time.perf_counter())
            await send(message)
        await app(scope, receive, record)

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=observe), base_url="http://benchmark") as client:
            response = await client.post("/api/auth/register", json={
                "email": f"quality-{uuid4().hex}@example.com", "password": "QualityBenchmark123!",
            })
            response.raise_for_status()
            auth = response.json()
            client.headers["Authorization"] = f"Bearer {auth['access_token']}"
            ids = await upload_corpus(client, dataset)
            output = {"retrieval": await retrieval(client, dataset)}
            args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
            if not args.skip_speed:
                output["long_chat_ttft"] = await long_chat_speed(client, packet_times, auth["user"]["id"], ids)
                output["pdf_extraction_and_split"] = await asyncio.to_thread(pdf_speed, ROOT)
            if args.live:
                output["live"] = await live_citations(client, dataset, ids)
            args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({k: v for k, v in output.items() if k != "live"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true", help="Send only the synthetic/account-free benchmark corpus to Groq")
    parser.add_argument("--skip-speed", action="store_true")
    asyncio.run(main(parser.parse_args()))
