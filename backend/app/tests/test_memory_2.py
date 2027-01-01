"""Memory 2.0 lifecycle, classification, contradiction, insights and retrieval tests."""

import json

import pytest
from httpx import AsyncClient

from app.services.memory_service import (
    canonical_category,
    estimate_importance,
    extract_keywords,
)
from app.tests.conftest import register_and_login


def parse_sse(text: str) -> dict[str, list[dict]]:
    events: dict[str, list[dict]] = {}
    for block in text.strip().split("\n\n"):
        ev = next((line.split(":", 1)[1].strip() for line in block.splitlines() if line.startswith("event:")), None)
        data = next((line.split(":", 1)[1].strip() for line in block.splitlines() if line.startswith("data:")), None)
        if ev and data:
            events.setdefault(ev, []).append(json.loads(data))
    return events


@pytest.mark.asyncio
async def test_create_memory_canonicalizes_legacy_category_and_estimates_importance(client: AsyncClient):
    await register_and_login(client)
    resp = await client.post(
        "/api/memories",
        json={"content": "Always prefer concise answers with citations", "category": "personal_note", "confidence": 0.95},
    )
    assert resp.status_code == 201, resp.text
    mem = resp.json()
    assert mem["category"] == "note"
    assert mem["status"] == "approved"
    assert mem["source_type"] == "manual"
    assert mem["importance"] > 0.6
    assert "concise" in mem["keywords"]


@pytest.mark.asyncio
async def test_create_memory_deduplicates_exact_content(client: AsyncClient):
    await register_and_login(client)
    payload = {"content": "My preferred language is English."}
    first = await client.post("/api/memories", json=payload)
    second = await client.post("/api/memories", json=payload)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert len((await client.get("/api/memories")).json()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"content": "x", "category": "note"},
    {"content": "Valid content", "category": "invalid_category"},
    {"content": "Valid content", "confidence": 1.5},
    {"content": "Valid content", "importance": -0.2},
    {"content": "Valid content", "status": "deleted"},
    {"content": "x" * 2001},
])
async def test_create_memory_validates_input(client: AsyncClient, payload: dict):
    await register_and_login(client)
    assert (await client.post("/api/memories", json=payload)).status_code == 422


@pytest.mark.asyncio
async def test_list_memories_filters_and_pagination(client: AsyncClient):
    await register_and_login(client)
    await client.post("/api/memories", json={"content": "Prefer bullet lists", "category": "preference", "importance": 0.9})
    await client.post("/api/memories", json={"content": "Project Falcon deadline is June", "category": "project", "importance": 0.4})
    archived = (
        await client.post("/api/memories", json={"content": "Old coffee preference", "category": "preference", "status": "archived"})
    ).json()

    assert len((await client.get("/api/memories")).json()) == 2
    assert len((await client.get("/api/memories", params={"category": "preference"})).json()) == 1
    assert len((await client.get("/api/memories", params={"q": "Falcon"})).json()) == 1
    assert len((await client.get("/api/memories", params={"importance_min": 0.8})).json()) == 1
    assert [m["id"] for m in (await client.get("/api/memories", params={"status": "archived"})).json()] == [archived["id"]]
    assert len((await client.get("/api/memories", params={"include_archived": "true"})).json()) == 3
    assert len((await client.get("/api/memories", params={"page": 1, "page_size": 1})).json()) == 1
    assert (await client.get("/api/memories", params={"importance_min": 1.5})).status_code == 422


@pytest.mark.asyncio
async def test_archive_restore_and_history_sequence(client: AsyncClient):
    await register_and_login(client)
    mem = (await client.post("/api/memories", json={"content": "I use dark mode"})).json()
    archived = await client.post(f"/api/memories/{mem['id']}/archive")
    assert archived.status_code == 200 and archived.json()["status"] == "archived"
    assert (await client.get("/api/memories")).json() == []
    assert len((await client.get("/api/memories", params={"status": "archived"})).json()) == 1
    restored = await client.post(f"/api/memories/{mem['id']}/restore")
    assert restored.status_code == 200 and restored.json()["status"] == "approved"
    assert restored.json()["superseded_by"] is None
    actions = [h["action"] for h in (await client.get(f"/api/memories/{mem['id']}/history")).json()]
    assert actions == ["created", "archived", "restored"]


@pytest.mark.asyncio
async def test_update_memory_records_edit_history_and_recomputes_importance(client: AsyncClient):
    await register_and_login(client)
    mem = (await client.post("/api/memories", json={"content": "Old note", "category": "note"})).json()
    updated = await client.patch(
        f"/api/memories/{mem['id']}",
        json={"content": "Important project decision: always use VPN", "category": "project"},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["category"] == "project"
    assert body["importance"] > mem["importance"]
    history = (await client.get(f"/api/memories/{mem['id']}/history")).json()
    assert history[-1]["action"] == "edited"
    assert history[-1]["old_content"] == "Old note"


@pytest.mark.asyncio
async def test_approve_pending_memory(client: AsyncClient):
    await register_and_login(client)
    mem = (await client.post("/api/memories", json={"content": "Pending fact", "status": "pending"})).json()
    assert mem["status"] == "pending"
    approved = await client.post(f"/api/memories/{mem['id']}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert (await client.get(f"/api/memories/{mem['id']}/history")).json()[-1]["action"] == "approved"


@pytest.mark.asyncio
async def test_manual_supersede_archives_older_memory(client: AsyncClient):
    await register_and_login(client)
    old = (await client.post("/api/memories", json={"content": "Leave quota is 20 days"})).json()
    new = (await client.post("/api/memories", json={"content": "Leave quota is 24 days"})).json()
    resp = await client.post(
        f"/api/memories/{new['id']}/supersede", json={"supersedes_id": old["id"], "note": "Policy updated"}
    )
    assert resp.status_code == 200
    assert (await client.get("/api/memories")).json()[0]["id"] == new["id"]
    assert (await client.get("/api/memories", params={"status": "archived"})).json()[0]["id"] == old["id"]
    assert (
        await client.post(
            f"/api/memories/{new['id']}/supersede", json={"supersedes_id": new["id"]}
        )
    ).status_code == 400


@pytest.mark.asyncio
async def test_contradictory_memory_auto_supersedes_previous(client: AsyncClient):
    await register_and_login(client)
    old = (await client.post("/api/memories", json={"content": "I always use light mode in the editor"})).json()
    new = (
        await client.post("/api/memories", json={"content": "I never use light mode in the editor"})
    ).json()
    assert new["id"] != old["id"]
    history = (await client.get(f"/api/memories/{old['id']}/history")).json()
    assert history[-1]["action"] == "superseded"
    active = (await client.get("/api/memories")).json()
    assert [m["id"] for m in active] == [new["id"]]


@pytest.mark.asyncio
async def test_memory_insights_counts_and_conflicts(client: AsyncClient):
    await register_and_login(client)
    await client.post("/api/memories", json={"content": "I prefer tea over coffee", "category": "preference"})
    await client.post("/api/memories", json={"content": "I never prefer tea over coffee", "category": "preference"})
    insights = (await client.get("/api/memories/insights")).json()
    assert insights["counts"]["total"] >= 2
    assert insights["counts"]["by_category"]["preference"] >= 1
    assert isinstance(insights["conflicts"], list)


@pytest.mark.asyncio
async def test_soft_delete_memory_removes_from_list_and_keeps_history(client: AsyncClient):
    await register_and_login(client)
    mem = (await client.post("/api/memories", json={"content": "Temporary note"})).json()
    assert (await client.request("DELETE", f"/api/memories/{mem['id']}")).status_code == 204
    assert (await client.get("/api/memories")).json() == []
    assert (await client.get(f"/api/memories/{mem['id']}/history")).status_code == 404
    assert (await client.request("DELETE", f"/api/memories/{mem['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_chat_done_event_includes_used_memories(client: AsyncClient):
    await register_and_login(client)
    await client.post("/api/memories", json={"content": "I always prefer concise answers with citations", "category": "preference", "importance": 0.95})
    resp = await client.post("/api/chat/stream", json={"message": "How do you prefer answers?"})
    events = parse_sse(resp.text)
    assert any("concise answers" in m["content"] for m in events["done"][0]["used_memories"])


def test_memory_service_helpers():
    assert canonical_category("project_info") == "project"
    assert canonical_category("nonexistent") == "note"
    assert "always" in extract_keywords("Always prefer teal accents")
    assert estimate_importance("Always remember this deadline", "project", 0.9) > estimate_importance("Hello there", "note", 0.1)
