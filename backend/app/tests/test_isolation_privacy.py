"""Cross-user authorization and privacy isolation across every data surface."""

import pytest
from httpx import AsyncClient

from app.services.ingestion_service import process_document
from app.tests.conftest import register_and_login

SECRET = "Alice confidential budget is 987654 INR for Project Falcon."


async def _two_users(client: AsyncClient) -> tuple[str, str]:
    a = await register_and_login(client, "alice@example.com")
    alice = a["access_token"]
    client.headers.clear()
    b = await register_and_login(client, "bob@example.com")
    bob = b["access_token"]
    client.headers.clear()
    return alice, bob


async def _as(client: AsyncClient, token: str):
    client.headers["Authorization"] = f"Bearer {token}"


async def _alice_document(client: AsyncClient, alice: str) -> str:
    await _as(client, alice)
    resp = await client.post(
        "/api/documents/upload",
        files={"file": ("alice-secret.txt", SECRET.encode(), "text/plain")},
    )
    assert resp.status_code == 201, resp.text
    await process_document(resp.json()["id"])
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_document_detail_preview_update_reprocess_and_delete_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    doc_id = await _alice_document(client, alice)
    await _as(client, bob)
    assert (await client.get(f"/api/documents/{doc_id}")).status_code == 404
    assert (await client.get(f"/api/documents/{doc_id}/preview")).status_code == 404
    assert (await client.patch(f"/api/documents/{doc_id}", json={"filename": "hijack"})).status_code == 404
    assert (await client.post(f"/api/documents/{doc_id}/reprocess")).status_code == 404
    assert (await client.request("DELETE", f"/api/documents/{doc_id}")).status_code == 404
    assert (await client.post(f"/api/documents/{doc_id}/reassign-collection")).status_code == 404


@pytest.mark.asyncio
async def test_document_list_and_search_never_expose_other_user_chunks(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _alice_document(client, alice)
    await _as(client, bob)
    docs = (await client.get("/api/documents")).json()
    assert docs["total"] == 0
    search = (await client.get("/api/search", params={"q": "Falcon", "mode": "hybrid"})).json()
    assert search["total"] == 0
    assert SECRET not in str(search)
    # Bob's own search history contains only his own query, never Alice's content
    history = (await client.get("/api/search/history")).json()
    assert len(history) == 1 and history[0]["query"] == "Falcon"
    assert SECRET not in str(history)


@pytest.mark.asyncio
async def test_collections_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _as(client, alice)
    col = (await client.post("/api/collections", json={"name": "Alice Private"})).json()
    await _as(client, bob)
    assert all(c["id"] != col["id"] for c in (await client.get("/api/collections")).json())
    assert (await client.patch(f"/api/collections/{col['id']}", json={"name": "Stolen"})).status_code == 404
    assert (await client.request("DELETE", f"/api/collections/{col['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_conversations_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _as(client, alice)
    conv = (await client.post("/api/conversations", json={"title": "Alice plans"})).json()
    await _as(client, bob)
    assert (await client.get("/api/conversations")).json() == []
    assert (await client.get(f"/api/conversations/{conv['id']}")).status_code == 404
    assert (await client.patch(f"/api/conversations/{conv['id']}", json={"title": "Stolen"})).status_code == 404
    assert (await client.request("DELETE", f"/api/conversations/{conv['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_chat_stream_rejects_foreign_conversation_and_foreign_documents(client: AsyncClient):
    alice, bob = await _two_users(client)
    doc_id = await _alice_document(client, alice)
    conv = (await client.post("/api/conversations", json={"title": "Alice chat"})).json()
    await _as(client, bob)
    resp = await client.post(
        "/api/chat/stream", json={"message": "tell me about Falcon", "conversation_id": conv["id"]}
    )
    assert resp.status_code == 404
    foreign_docs = await client.post(
        "/api/chat/stream", json={"message": "tell me about Falcon", "document_ids": [doc_id]}
    )
    assert foreign_docs.status_code == 200
    assert "987654" not in foreign_docs.text
    assert "Falcon" not in foreign_docs.text
    regen = await client.post("/api/chat/regenerate", json={"conversation_id": conv["id"]})
    assert regen.status_code == 404


@pytest.mark.asyncio
async def test_memories_are_private_across_all_operations(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _as(client, alice)
    resp = (
        await client.post(
            "/api/memories", json={"content": "Alice uses project code Falcon", "category": "project"}
        )
    )
    assert resp.status_code == 201, resp.text
    mem = resp.json()
    await _as(client, bob)
    assert (await client.get("/api/memories")).json() == []
    assert (await client.get("/api/memories/insights")).json()["counts"]["total"] == 0
    assert (await client.get(f"/api/memories/{mem['id']}/history")).status_code == 404
    for suffix in ("approve", "archive", "restore"):
        assert (await client.post(f"/api/memories/{mem['id']}/{suffix}")).status_code == 404
    assert (await client.patch(f"/api/memories/{mem['id']}", json={"content": "hijack"})).status_code == 404
    assert (await client.request("DELETE", f"/api/memories/{mem['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_graph_is_private_for_build_entities_and_relationships(client: AsyncClient):
    alice, bob = await _two_users(client)
    doc_id = await _alice_document(client, alice)
    await _as(client, alice)
    entity = (await client.post("/api/graph/entities", json={"name": "Falcon"})).json()
    await _as(client, bob)
    assert (await client.get("/api/graph")).json()["entities"] == []
    assert (await client.post("/api/graph/build", json={"document_ids": [doc_id]})).status_code == 404
    assert (await client.get(f"/api/graph/entities/{entity['id']}/neighbors")).status_code == 404
    assert (
        await client.post(
            "/api/graph/entities/00000000-0000-0000-0000-000000000001/merge",
            json={"into_entity_id": "00000000-0000-0000-0000-000000000002"},
        )
    ).status_code == 404
    assert (await client.request("DELETE", "/api/graph/relationships/00000000-0000-0000-0000-000000000001")).status_code == 404
    assert (await client.get("/api/graph/context", params={"q": "Falcon"})).json() == {"facts": []}


@pytest.mark.asyncio
async def test_research_reports_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _alice_document(client, alice)
    await _as(client, alice)
    run = (await client.post("/api/research/run", json={"question": "What is Project Falcon?"})).json()
    report_id = run["report"]["id"]
    await _as(client, bob)
    assert (await client.get("/api/research/reports")).json() == []
    assert (await client.get(f"/api/research/reports/{report_id}")).status_code == 404


@pytest.mark.asyncio
async def test_study_decks_and_reviews_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    doc_id = await _alice_document(client, alice)
    await _as(client, alice)
    deck = (
        await client.post(
            "/api/study/generate", json={"topic": "Falcon", "document_ids": [doc_id], "count": 3}
        )
    ).json()
    await _as(client, bob)
    assert (await client.get("/api/study/decks")).json() == []
    assert (await client.get("/api/study/due")).json() == []
    assert (await client.get(f"/api/study/decks/{deck['id']}")).status_code == 404
    assert (
        await client.post(
            f"/api/study/decks/{deck['id']}/review", json={"item_id": "item-1", "score": 1.0}
        )
    ).status_code == 404
    assert (await client.post("/api/study/generate", json={"topic": "Falcon"})).status_code == 400


@pytest.mark.asyncio
async def test_productivity_actions_and_briefings_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _as(client, alice)
    action = (await client.post("/api/productivity/actions", json={"text": "Call Falcon vendor"})).json()
    await client.post("/api/productivity/briefings/generate", params={"period": "daily"})
    await _as(client, bob)
    assert (await client.get("/api/productivity/actions")).json() == []
    assert (await client.get("/api/productivity/briefings")).json() == []
    assert (
        await client.patch(f"/api/productivity/actions/{action['id']}", json={"status": "done"})
    ).status_code == 404


@pytest.mark.asyncio
async def test_comparisons_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    doc_id = await _alice_document(client, alice)
    await _as(client, alice)
    other = (
        await client.post(
            "/api/documents/upload",
            files={"file": ("alice-other.txt", b"Another Alice document about budgets.", "text/plain")},
        )
    ).json()["id"]
    await process_document(other)
    comp = (
        await client.post("/api/comparisons/", json={"document_ids": [doc_id, other]})
    ).json()
    await _as(client, bob)
    assert (await client.get("/api/comparisons/")).json() == []
    assert (await client.get(f"/api/comparisons/{comp['id']}")).status_code == 404
    assert (await client.get(f"/api/comparisons/{comp['id']}/export")).status_code == 404
    assert (await client.request("DELETE", f"/api/comparisons/{comp['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_voice_sessions_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _as(client, alice)
    cmd = (await client.post("/api/voice/command", json={"transcript": "open memory"})).json()
    await _as(client, bob)
    assert (await client.get("/api/voice/sessions")).json() == []
    assert (
        await client.post(
            "/api/voice/respond", json={"transcript": "hello", "session_id": cmd["session_id"]}
        )
    ).json()["session_id"] != cmd["session_id"]


@pytest.mark.asyncio
async def test_verification_endpoints_are_private(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _alice_document(client, alice)
    await _as(client, alice)
    conv = (await client.post("/api/conversations", json={"title": "Alice verify"})).json()
    await _as(client, bob)
    assert (await client.get("/api/verification")).json() == []
    assert (
        await client.get("/api/verification", params={"conversation_id": conv["id"]})
    ).status_code == 404
    assert (
        await client.post(
            "/api/verification/check", json={"answer": "The budget is 987654 INR"}
        )
    ).json()["coverage_score"] == 0.0


@pytest.mark.asyncio
async def test_security_export_audit_and_purge_only_affect_owned_data(client: AsyncClient):
    alice, bob = await _two_users(client)
    await _alice_document(client, alice)
    await _as(client, alice)
    await client.post("/api/memories", json={"content": "Alice alone"})

    await _as(client, bob)
    await client.post(
        "/api/documents/upload",
        files={"file": ("bob.txt", b"Bob-owned content only.", "text/plain")},
    )
    assert (await client.delete("/api/security/derived-data")).status_code == 200

    await _as(client, alice)
    export = (await client.get("/api/security/export")).json()
    assert any("Alice confidential budget" in str(c) for c in export["document_chunks"])
    assert all("Bob-owned content" not in str(c) for c in export["document_chunks"])
    assert all("Bob-owned" not in str(m) for m in export["memories"])
    assert all(entry["user_id"] == export["account"]["id"] for entry in export["audit_logs"])
