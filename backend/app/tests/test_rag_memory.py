import json

import pytest
from httpx import AsyncClient

from app.services.ingestion_service import process_document
from app.tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_hybrid_retrieval_search_and_chat_stream(client: AsyncClient, deterministic_embeddings):
    await register_and_login(client)

    docs = [
        ("leave_policy.txt", "Employees at Nimbus Labs receive 24 paid annual leave days and 10 sick leave days per calendar year. Maternity leave is 26 weeks."),
        ("office_setup.txt", "Our office in Pune uses standing desks and ergonomic chairs. Wi-Fi network name is NimbusGuest for visitors."),
        ("diet_plan.txt", "My meal plan includes oats and almonds for breakfast, dal and rice for lunch, and paneer salad for dinner."),
    ]
    for fname, text in docs:
        r = await client.post("/api/documents/upload", files={"file": (fname, text.encode(), "text/plain")})
        assert r.status_code == 201
        await process_document(r.json()["id"])

    # Hybrid search returns matching passages with metadata
    s = await client.get("/api/search", params={"q": "annual leave days", "mode": "hybrid"})
    assert s.status_code == 200
    data = s.json()
    assert data["total"] >= 1
    assert any("leave_policy.txt" == item["filename"] for item in data["results"])
    top = data["results"][0]
    assert "leave" in top["snippet"].lower()
    assert top["page_number"] >= 1

    # Keyword & semantic modes
    sk = await client.get("/api/search", params={"q": "NimbusGuest", "mode": "keyword"})
    assert sk.json()["total"] >= 1
    sv = await client.get("/api/search", params={"q": "how many paid leave days", "mode": "semantic"})
    assert sv.status_code == 200

    # History recorded
    hist = await client.get("/api/search/history")
    assert hist.status_code == 200 and len(hist.json()) >= 2

    # Chat stream without LLM configured: honest notice + real citations from user's docs
    conv = await client.post("/api/conversations", json={"title": "HR Questions"})
    conv_id = conv.json()["id"]
    events = []
    async with client.stream(
        "POST",
        "/api/chat/stream",
        json={"message": "How many annual leave days do employees get?", "conversation_id": conv_id},
    ) as resp:
        assert resp.status_code == 200
        raw = await resp.aread()
    for block in raw.decode("utf-8").strip().split("\n\n"):
        ev_name, ev_data = None, None
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                ev_data = line[5:].strip()
        if ev_name and ev_data:
            events.append((ev_name, json.loads(ev_data)))

    event_types = [e[0] for e in events]
    assert "citations" in event_types
    assert "done" in event_types
    citations_ev = next(d for n, d in events if n == "citations")
    assert any(c["filename"] == "leave_policy.txt" for c in citations_ev)
    assert all("page_number" in c for c in citations_ev)

    # Conversation persisted with user + assistant messages
    conv_detail = await client.get(f"/api/conversations/{conv_id}")
    assert conv_detail.status_code == 200
    msgs = conv_detail.json()["messages"]
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"
    assert len(msgs[1]["citations"]) >= 1

    # Filter chat to a specific document only (restrict retrieval scope)
    office_id = next(d for d in [await client.get("/api/documents")][0].json()["items"] if d["filename"] == "office_setup.txt")["id"]
    async with client.stream(
        "POST",
        "/api/chat/stream",
        json={"message": "What is the wifi password?", "conversation_id": conv_id, "document_ids": [office_id]},
    ) as resp2:
        raw2 = await resp2.aread()
    assert b"office_setup.txt" in raw2 or b"citations" in raw2

    # Rename and delete conversation
    ren = await client.patch(f"/api/conversations/{conv_id}", json={"title": "Leave Policy Chat"})
    assert ren.json()["title"] == "Leave Policy Chat"
    dele = await client.delete(f"/api/conversations/{conv_id}")
    assert dele.status_code == 204
    assert (await client.get(f"/api/conversations/{conv_id}")).status_code == 404


@pytest.mark.asyncio
async def test_memory_crud_extraction_retrieval_and_isolation(client: AsyncClient, db_session):
    await register_and_login(client, "memuser@example.com")

    # Create memory
    m = await client.post(
        "/api/memories", json={"category": "preference", "content": "I prefer concise answers in bullet points"}
    )
    assert m.status_code == 201
    mem_id = m.json()["id"]

    # Duplicate content returns existing entry (no duplicates)
    m2 = await client.post(
        "/api/memories", json={"category": "preference", "content": "I prefer concise answers in bullet points"}
    )
    assert m2.json()["id"] == mem_id

    # Update memory
    upd = await client.patch(f"/api/memories/{mem_id}", json={"content": "I prefer very brief bullet point answers"})
    assert upd.status_code == 200 and "brief" in upd.json()["content"]

    # Chat with explicit preference triggers heuristic memory extraction when LLM is offline
    async with client.stream(
        "POST",
        "/api/chat/stream",
        json={"message": "Remember that my favorite editor is Neovim. I prefer dark mode."},
    ) as resp:
        raw = await resp.aread()
    assert b"event: done" in raw

    mems = await client.get("/api/memories")
    contents = [m["content"] for m in mems.json()]
    assert any("Neovim" in c for c in contents), f"Expected Neovim memory in {contents}"

    # Cross-chat memory retrieval for a related query
    from sqlalchemy import select

    from app.models import Memory
    from app.services.memory_service import retrieve_relevant_memories

    row = (await db_session.execute(select(Memory).where(Memory.content.ilike("%Neovim%")))).scalars().first()
    assert row is not None
    rel = await retrieve_relevant_memories(db_session, row.user_id, "editor Neovim preference")
    assert any("Neovim" in m.content for m in rel)

    # Delete memory
    del_res = await client.delete(f"/api/memories/{mem_id}")
    assert del_res.status_code == 204
    mems2 = await client.get("/api/memories")
    assert all(m["id"] != mem_id for m in mems2.json())


@pytest.mark.asyncio
async def test_chat_stream_with_llm_citations_fallback_and_regenerate(client: AsyncClient, monkeypatch):
    await register_and_login(client, "llmchat@example.com")
    r = await client.post(
        "/api/documents/upload",
        files={"file": ("policy.txt", b"Remote work policy allows 3 days per week from home. Core hours are 10am to 4pm.", "text/plain")},
    )
    await process_document(r.json()["id"])

    from app.services.llm_service import llm_service

    captured = {}

    async def fake_stream_chat(messages, system="", **kwargs):
        captured["system"] = system
        captured["messages"] = messages

        async def gen():
            yield {"type": "token", "text": "You can work from home "}
            yield {"type": "token", "text": "3 days per week 【1】."}
            yield {"type": "meta", "provider": "groq", "model": "llama-3.1-8b-instant", "used_fallback": True}

        return gen(), "gemini", "gemini-2.5-flash", False

    monkeypatch.setattr(llm_service, "is_configured", lambda: True)
    monkeypatch.setattr(llm_service, "stream_chat", fake_stream_chat)
    monkeypatch.setattr(llm_service, "gemini_key", "fake")
    monkeypatch.setattr(llm_service, "groq_key", "fake")

    async def noop_bg(*args, **kwargs):
        return None

    monkeypatch.setattr("app.services.chat_service._background_memory_extraction", noop_bg)

    async with client.stream(
        "POST", "/api/chat/stream", json={"message": "How many days can I work from home?"}
    ) as resp:
        assert resp.status_code == 200
        raw = (await resp.aread()).decode("utf-8")

    assert "event: citations" in raw
    assert "policy.txt" in raw
    assert "You can work from home " in raw
    assert "groq:llama-3.1-8b-instant" in raw
    assert "untrusted_document" in captured["system"]

    # Find conversation and test regenerate (replaces trailing assistant message without duplicating user message)
    convs = (await client.get("/api/conversations")).json()
    cid = convs[0]["id"]
    async with client.stream("POST", "/api/chat/regenerate", json={"conversation_id": cid}) as resp2:
        assert resp2.status_code == 200
        raw2 = (await resp2.aread()).decode("utf-8")
    assert "3 days per week" in raw2

    detail = (await client.get(f"/api/conversations/{cid}")).json()
    roles = [m["role"] for m in detail["messages"]]
    assert roles == ["user", "assistant"], roles
    assert detail["messages"][-1]["citations"][0]["filename"] == "policy.txt"

    # Stats overview reflects activity
    stats = (await client.get("/api/stats/overview")).json()
    assert stats["documents_ready"] == 1
    assert stats["conversations"] == 1


@pytest.mark.asyncio
async def test_real_local_embedding_model_dimension():
    from app.services.embedding_service import embedding_service

    vecs = await embedding_service._embed_local(["Personal RAG assistant knowledge base", "?????? ????"])
    assert len(vecs) == 2
    assert len(vecs[0]) == 384
    import numpy as np

    norm = float(np.linalg.norm(vecs[0]))
    assert abs(norm - 1.0) < 0.01
