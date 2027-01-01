"""Chat streaming, conversation lifecycle and SSE contract tests."""

import asyncio
import json
import uuid

import pytest
from httpx import AsyncClient

from app.services.ingestion_service import process_document
from app.services.llm_service import llm_service
from app.tests.conftest import register_and_login

POLICY = (
    "Annual Leave Policy: Full-time employees receive 24 days of paid annual leave per calendar year. "
    "Leave requests must be submitted at least 7 days in advance using the HR portal. "
    "Unused leave up to 5 days may be carried into the next year."
)


def parse_sse(text: str) -> dict[str, list[dict]]:
    events: dict[str, list[dict]] = {}
    for block in text.strip().split("\n\n"):
        lines = block.splitlines()
        ev = next((line.split(":", 1)[1].strip() for line in lines if line.startswith("event:")), None)
        data = next((line.split(":", 1)[1].strip() for line in lines if line.startswith("data:")), None)
        if ev and data:
            events.setdefault(ev, []).append(json.loads(data))
    return events


async def _upload(client: AsyncClient, filename: str, content: str) -> str:
    resp = await client.post(
        "/api/documents/upload",
        files={"file": (filename, content.encode(), "text/plain")},
    )
    assert resp.status_code == 201, resp.text
    await process_document(resp.json()["id"])
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_chat_providers_reports_honest_configuration(client: AsyncClient):
    await register_and_login(client)
    resp = await client.get("/api/chat/providers")
    assert resp.status_code == 200
    body = resp.json()
    assert body["configured_providers"] == []
    assert body["embedding_provider"] == "local"
    assert body["primary"] == "gemini"


@pytest.mark.asyncio
async def test_chat_stream_creates_conversation_and_persists_messages(client: AsyncClient):
    await register_and_login(client)
    resp = await client.post("/api/chat/stream", json={"message": "What is the annual leave policy?"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers["cache-control"] == "no-cache"
    events = parse_sse(resp.text)
    assert "meta" in events and "token" in events and "done" in events
    conv_id = events["meta"][0]["conversation_id"]
    assert events["done"][0]["conversation_id"] == conv_id
    assert events["done"][0]["model"] == "retrieval-only"

    conversation = (await client.get(f"/api/conversations/{conv_id}")).json()
    assert len(conversation["messages"]) == 2
    assert conversation["messages"][0]["role"] == "user"
    assert conversation["messages"][1]["role"] == "assistant"
    assert conversation["title"] == "What is the annual leave policy?"


@pytest.mark.asyncio
async def test_chat_stream_cites_uploaded_document_and_stores_verification(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "leave.txt", POLICY)
    resp = await client.post("/api/chat/stream", json={"message": "How many annual leave days?"})
    events = parse_sse(resp.text)
    # The "citations" event payload is a list of citation dicts.
    citations = events["citations"][0]
    assert citations[0]["filename"] == "leave.txt"
    assert "24 days" in events["token"][0]["delta"]
    assert events["verification"][0]["coverage_score"] > 0

    assistant_id = events["done"][0]["message_id"]
    verif = await client.get(f"/api/verification/{assistant_id}")
    assert verif.status_code == 200
    assert verif.json()["coverage_score"] > 0


@pytest.mark.asyncio
async def test_chat_stream_without_documents_states_no_relevant_passages(client: AsyncClient):
    await register_and_login(client)
    resp = await client.post("/api/chat/stream", json={"message": "Tell me about Mars colonies"})
    events = parse_sse(resp.text)
    assert "No relevant passages were found" in events["token"][0]["delta"]
    assert "citations" not in events


@pytest.mark.asyncio
@pytest.mark.parametrize("rate_limited", [False, True])
async def test_provider_outage_without_passages_reports_provider_error(client: AsyncClient, monkeypatch, rate_limited):
    await register_and_login(client)

    async def unavailable(*args, **kwargs):
        async def events():
            yield {
                "type": "error", "provider": "groq", "model": "test",
                "message": "The AI provider is temporarily unavailable. Please try again.",
                "rate_limit": {"provider": "groq", "retry_after_seconds": 120} if rate_limited else None,
            }

        return events(), "groq", "test", False

    monkeypatch.setattr(llm_service, "is_configured", lambda: True)
    monkeypatch.setattr(llm_service, "stream_chat", unavailable)
    response = await client.post("/api/chat/stream", json={"message": "What is Python?"})
    assert response.status_code == 200
    events = parse_sse(response.text)
    expected = "Groq rate limit reached. Try again in about 2 min." if rate_limited else "AI provider is temporarily unavailable"
    assert expected in events["token"][0]["delta"]
    assert "documents" not in events["token"][0]["delta"]
    assert "citations" not in events
    assert events["done"][0]["used_fallback"] is True


@pytest.mark.asyncio
async def test_general_chat_does_not_attribute_answer_to_unrelated_documents(client: AsyncClient, monkeypatch):
    await register_and_login(client)
    doc_id = await _upload(client, "leave.txt", POLICY)
    answer = "A database is an organized collection of data."

    async def fake_stream_chat(messages, system="", **kwargs):
        assert messages[-1]["content"] == "what is databases"
        assert "Answer ordinary general-knowledge questions directly" in system
        assert "Annual Leave Policy" in system
        assert "For a document-specific request with missing evidence" in system

        async def events():
            yield {"type": "meta", "provider": "groq", "model": "test-model"}
            yield {"type": "token", "text": answer}

        return events(), "groq", "test-model", False

    monkeypatch.setattr(llm_service, "is_configured", lambda: True)
    monkeypatch.setattr(llm_service, "stream_chat", fake_stream_chat)
    response = await client.post(
        "/api/chat/stream", json={"message": "what is databases", "document_ids": [doc_id]},
    )
    assert response.status_code == 200, response.text
    events = parse_sse(response.text)
    assert events["token"][0]["delta"] == answer
    assert events["citations"][-1] == []
    detail = await client.get(f"/api/conversations/{events['done'][0]['conversation_id']}")
    assert detail.json()["messages"][-1]["citations"] == []


@pytest.mark.asyncio
async def test_chat_stream_rejects_empty_and_oversized_messages(client: AsyncClient):
    await register_and_login(client)
    assert (await client.post("/api/chat/stream", json={"message": ""})).status_code == 422
    assert (await client.post("/api/chat/stream", json={"message": " "})).status_code == 422
    assert (await client.post("/api/chat/stream", json={"message": "x" * 20001})).status_code == 422


@pytest.mark.asyncio
async def test_chat_stream_rejects_invalid_conversation_id(client: AsyncClient):
    await register_and_login(client)
    assert (
        await client.post(
            "/api/chat/stream", json={"message": "hello", "conversation_id": "not-a-uuid"}
        )
    ).status_code == 400
    assert (
        await client.post(
            "/api/chat/stream", json={"message": "hello", "conversation_id": str(uuid.uuid4())}
        )
    ).status_code == 404


@pytest.mark.asyncio
async def test_conversation_create_list_rename_and_soft_delete(client: AsyncClient):
    await register_and_login(client)
    created = await client.post("/api/conversations", json={"title": "First chat"})
    assert created.status_code == 201
    conv_id = created.json()["id"]
    assert created.json()["messages"] == []

    listed = (await client.get("/api/conversations")).json()
    assert [c["id"] for c in listed] == [conv_id]

    renamed = await client.patch(
        f"/api/conversations/{conv_id}", json={"title": "Renamed chat", "selected_document_ids": []}
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Renamed chat"

    deleted = await client.request("DELETE", f"/api/conversations/{conv_id}")
    assert deleted.status_code == 204
    assert (await client.get("/api/conversations")).json() == []
    assert (await client.get(f"/api/conversations/{conv_id}")).status_code == 404
    assert (await client.request("DELETE", f"/api/conversations/{conv_id}")).status_code == 404


@pytest.mark.asyncio
async def test_conversation_list_pagination_and_validation(client: AsyncClient):
    await register_and_login(client)
    for i in range(5):
        assert (await client.post("/api/conversations", json={"title": f"Chat {i}"})).status_code == 201
    assert len((await client.get("/api/conversations", params={"page": 1, "page_size": 2})).json()) == 2
    assert len((await client.get("/api/conversations", params={"page": 3, "page_size": 2})).json()) == 1
    assert (await client.get("/api/conversations", params={"page": 0})).status_code == 422
    assert (await client.get("/api/conversations", params={"page_size": 101})).status_code == 422
    assert (await client.patch("/api/conversations/00000000-0000-0000-0000-000000000001", json={"title": "X"})).status_code == 404


@pytest.mark.asyncio
async def test_regenerate_replaces_last_assistant_message(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "policy.txt", POLICY)
    first = parse_sse((await client.post("/api/chat/stream", json={"message": "How many leave days?"})).text)
    conv_id = first["meta"][0]["conversation_id"]
    before = (await client.get(f"/api/conversations/{conv_id}")).json()["messages"]
    assert len(before) == 2

    regen = await client.post("/api/chat/regenerate", json={"conversation_id": conv_id})
    assert regen.status_code == 200
    events = parse_sse(regen.text)
    assert "done" in events
    after = (await client.get(f"/api/conversations/{conv_id}")).json()["messages"]
    assert len(after) == 2
    assert after[0]["content"] == "How many leave days?"
    assert "24 days" in after[1]["content"]


@pytest.mark.asyncio
async def test_regenerate_without_user_message_returns_400(client: AsyncClient):
    await register_and_login(client)
    conv = (await client.post("/api/conversations", json={"title": "Empty"})).json()
    resp = await client.post("/api/chat/regenerate", json={"conversation_id": conv["id"]})
    assert resp.status_code == 400
    assert (await client.post("/api/chat/regenerate", json={"conversation_id": "bad"})).status_code == 400
    assert (await client.post("/api/chat/regenerate", json={})).status_code == 400


@pytest.mark.asyncio
async def test_chat_respects_selected_document_ids(client: AsyncClient):
    await register_and_login(client)
    doc_a = await _upload(client, "allowed.txt", POLICY)
    doc_b = await _upload(client, "blocked.txt", "Secret rocket fuel formula is 42 percent kerosene.")
    resp = await client.post(
        "/api/chat/stream",
        json={"message": "What is the secret rocket fuel formula?", "document_ids": [doc_a]},
    )
    events = parse_sse(resp.text)
    assert "42 percent" not in resp.text
    conv_id = events["meta"][0]["conversation_id"]
    detail = (await client.get(f"/api/conversations/{conv_id}")).json()
    assert detail["selected_document_ids"] == [doc_a], f"doc_a={doc_a} detail={detail}"
    assert doc_b not in resp.text

    cleared = await client.post("/api/chat/stream", json={
        "message": "What is the secret rocket fuel formula?",
        "conversation_id": conv_id, "document_ids": [],
    })
    assert doc_b in cleared.text
    detail = (await client.get(f"/api/conversations/{conv_id}")).json()
    assert detail["selected_document_ids"] == []


@pytest.mark.asyncio
async def test_long_conversation_triggers_history_window_without_error(client: AsyncClient):
    await register_and_login(client)
    conv = (await client.post("/api/conversations", json={"title": "Long"})).json()
    for i in range(18):
        resp = await client.post(
            "/api/chat/stream",
            json={"message": f"Message number {i} about routine notes", "conversation_id": conv["id"]},
        )
        assert resp.status_code == 200, resp.text
        events = parse_sse(resp.text)
        assert "done" in events
    detail = (await client.get(f"/api/conversations/{conv['id']}")).json()
    assert len(detail["messages"]) == 36


@pytest.mark.asyncio
async def test_concurrent_chat_streams_isolate_conversations(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "concurrent.txt", POLICY)
    responses = await asyncio.gather(
        *[
            client.post("/api/chat/stream", json={"message": f"Question {i} about annual leave?"})
            for i in range(4)
        ]
    )
    assert all(r.status_code == 200 for r in responses)
    conv_ids = {parse_sse(r.text)["meta"][0]["conversation_id"] for r in responses}
    assert len(conv_ids) == 4
    assert all("24 days" in r.text for r in responses)


@pytest.mark.asyncio
async def test_chat_stream_rate_limit_returns_429(client: AsyncClient):
    await register_and_login(client)
    for _ in range(30):
        r = await client.post("/api/chat/stream", json={"message": "ping"})
        assert r.status_code == 200, r.text
    blocked = await client.post("/api/chat/stream", json={"message": "ping"})
    assert blocked.status_code == 429
