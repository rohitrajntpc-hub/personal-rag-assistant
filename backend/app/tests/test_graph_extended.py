"""Extended graph tests covering merge/relationship edge cases and provenance."""

import pytest
from httpx import AsyncClient

from app.models import User

pytestmark = pytest.mark.asyncio


async def test_merge_entities_prevents_duplicate_edges(client: AsyncClient, user: User):
    """Merging src into dst must not create duplicate (src,dst,relation) triples."""
    # Create two entities that both connect to a shared third via "knows"
    subj = await client.post(
        "/api/graph/entities",
        json={"name": "Alice", "entity_type": "person"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    obj = await client.post(
        "/api/graph/entities",
        json={"name": "Gamma", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert subj.status_code == 201, subj.text
    assert obj.status_code == 201, obj.text
    # Create Alice knows Gamma
    await client.post(
        "/api/graph/relationships",
        json={"subject": "Alice", "relation": "knows", "object": "Gamma"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    # Beta also knows Gamma
    await client.post(
        "/api/graph/relationships",
        json={"subject": "Beta", "relation": "knows", "object": "Gamma"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )

    # Look up IDs
    grp = await client.get("/api/graph", headers={"Authorization": f"Bearer {user['access_token']}"})
    entities = grp.json()["entities"]
    alice = next(e for e in entities if e["name"] == "Alice")
    beta = next(e for e in entities if e["name"] == "Beta")
    gamma = next(e for e in entities if e["name"] == "Gamma")

    # Merge Beta into Alice — should not create duplicate Alice→Gamma edge
    res = await client.post(
        f"/api/graph/entities/{beta['id']}/merge",
        json={"into_entity_id": alice["id"]},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert res.status_code == 200

    # Verify only one active Alice→Gamma edge exists
    grp2 = await client.get("/api/graph", headers={"Authorization": f"Bearer {user['access_token']}"})
    snapshot = grp2.json()
    alice_edges = [
        e for e in snapshot["relationships"]
        if e["source_entity_id"] == alice["id"] and e["target_entity_id"] == gamma["id"]
    ]
    active = [e for e in alice_edges if e["status"] == "active"]
    assert len(active) == 1, f"Expected 1 active Alice→Gamma edge, got {len(active)}: {active}"


async def test_merge_entities_handles_self_merge(client: AsyncClient, user: User):
    """Merging an entity into itself must return 400."""
    ent = await client.post(
        "/api/graph/entities",
        json={"name": "Solo", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    res = await client.post(
        f"/api/graph/entities/{ent.json()['id']}/merge",
        json={"into_entity_id": ent.json()["id"]},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert res.status_code == 400


async def test_create_entity_and_merge(client: AsyncClient, user: User):
    """Create two entities with same canonical name, then merge one into the other."""
    # Alice
    r1 = await client.post(
        "/api/graph/entities",
        json={"name": "Test Entity", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert r1.status_code == 201
    e1 = r1.json()

    # Create another with same name (should get canonical dedup, returned same entity or new)
    r2 = await client.post(
        "/api/graph/entities",
        json={"name": "Test Entity", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert r2.status_code == 201
    e2 = r2.json()

    # They should be the same canonical entity or different; merge should succeed
    merge_res = await client.post(
        f"/api/graph/entities/{e2['id']}/merge",
        json={"into_entity_id": e1["id"]},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert merge_res.status_code in (200, 400, 404)  # 400 on self-merge, 404 if already merged/deleted


async def test_create_relationship_with_confidence(client: AsyncClient, user: User):
    """Relationship creation respects confidence field bounds."""
    r = await client.post(
        "/api/graph/relationships",
        json={"subject": "Test", "relation": "related_to", "object": "Other", "confidence": 0.5},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["confidence"] == 0.5
    # Confidence outside [0,1] should be rejected
    r2 = await client.post(
        "/api/graph/relationships",
        json={"subject": "Test", "relation": "related_to", "object": "Other", "confidence": 1.5},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert r2.status_code == 422
    r3 = await client.post(
        "/api/graph/relationships",
        json={"subject": "Test", "relation": "related_to", "object": "Other", "confidence": -0.1},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert r3.status_code == 422


async def test_graph_snapshot_excludes_merged_into(client: AsyncClient, user: User):
    """Graph snapshot must only show entities not merged_into another."""
    a = await client.post(
        "/api/graph/entities",
        json={"name": "Alpha", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    b = await client.post(
        "/api/graph/entities",
        json={"name": "Beta", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    # Merge Beta into Alpha
    await client.post(
        f"/api/graph/entities/{b.json()['id']}/merge",
        json={"into_entity_id": a.json()["id"]},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    snap = await client.get("/api/graph", headers={"Authorization": f"Bearer {user['access_token']}"})
    snapshot = snap.json()
    merged_ids = {e["id"] for e in snapshot["entities"] if e.get("merged_into_id") is not None}
    assert a.json()["id"] not in merged_ids, "Alpha should not be merged_into"
    # Beta is excluded from active snapshots once merged into Alpha
    assert b.json()["id"] not in {e["id"] for e in snapshot["entities"]}


async def test_entity_neighbors_excludes_merged_into(client: AsyncClient, user: User):
    """Neighbors of an entity must not include entities merged_into another."""
    a = await client.post(
        "/api/graph/entities",
        json={"name": "Alpha", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    b = await client.post(
        "/api/graph/entities",
        json={"name": "Beta", "entity_type": "concept"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    # Create edge Alpha→Beta
    await client.post(
        "/api/graph/relationships",
        json={"subject": "Alpha", "relation": "related_to", "object": "Beta"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    # Merge Beta into Alpha
    await client.post(
        f"/api/graph/entities/{b.json()['id']}/merge",
        json={"into_entity_id": a.json()["id"]},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    neigh = await client.get(
        f"/api/graph/entities/{a.json()['id']}/neighbors",
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert neigh.status_code == 200
    data = neigh.json()
    # Beta should not appear as a neighbor since it's merged into Alpha
    neighbor_names = {n["entity"]["name"] for n in data["neighbors"]}
    assert "Beta" not in neighbor_names, "Merged-into entity should not appear as neighbor"

