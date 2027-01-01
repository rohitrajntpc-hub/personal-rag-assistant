import pytest

from app.services.graph_service import extract_statements
from app.tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_knowledge_graph_build_provenance_query_and_isolation(client):
    await register_and_login(client, "graph_a@example.com")
    up = await client.post(
        "/api/documents/upload",
        files={
            "file": (
                "architecture.txt",
                (
                    b"Asha leads the Phoenix project. The Phoenix project uses pgvector. "
                    b"pgvector is a PostgreSQL extension. PostgreSQL supports hybrid search."
                ),
                "text/plain",
            )
        },
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]
    from app.services.ingestion_service import process_document

    await process_document(doc_id)

    build = await client.post("/api/graph/build", json={"include_memories": False})
    assert build.status_code == 200, build.text
    assert build.json()["edges_created"] >= 3
    assert build.json()["extraction_mode"] == "deterministic"

    snap = (await client.get("/api/graph")).json()
    assert snap["stats"]["entity_count"] >= 4
    assert snap["stats"]["relationship_count"] >= 3
    assert snap["stats"]["provenance_count"] == snap["stats"]["relationship_count"]
    edge = next(e for e in snap["relationships"] if e["relation"] == "uses")
    assert edge["source_name"] == "Phoenix project" and edge["target_name"] == "pgvector"
    assert edge["sources"][0]["source_type"] == "document"
    assert edge["sources"][0]["document_id"] == doc_id
    assert edge["sources"][0]["snippet"]

    # Rebuild reinforces rather than duplicating edges
    again = (await client.post("/api/graph/build", json={"include_memories": False})).json()
    assert again["edges_created"] == 0 and again["edges_reinforced"] >= 3

    phoenix = next(e for e in snap["entities"] if e["canonical_name"] == "phoenix project")
    neighbors = (await client.get(f"/api/graph/entities/{phoenix['id']}/neighbors")).json()
    assert len(neighbors["neighbors"]) >= 2
    ctx = (await client.get("/api/graph/context?q=Phoenix%20project")).json()
    assert any("Phoenix project" in f for f in ctx["facts"])

    # Manual entity/edge, merge and deactivation
    e1 = (await client.post("/api/graph/entities", json={"name": "Rohan", "entity_type": "person"})).json()
    e2 = (await client.post("/api/graph/entities", json={"name": "Rohit", "entity_type": "person"})).json()
    rel = await client.post(
        "/api/graph/relationships",
        json={"subject": "Rohan", "relation": "works_with", "object": "PostgreSQL", "note": "Manual note"},
    )
    assert rel.status_code == 201 and rel.json()["created"] is True
    merged = await client.post(f"/api/graph/entities/{e1['id']}/merge", json={"into_entity_id": e2["id"]})
    assert merged.status_code == 200 and merged.json()["relationships_moved"] >= 1
    snap2 = (await client.get("/api/graph")).json()
    assert not any(x["id"] == e1["id"] for x in snap2["entities"])
    r_id = rel.json()["id"]
    assert (await client.delete(f"/api/graph/relationships/{r_id}")).status_code == 204
    assert (await client.delete(f"/api/graph/relationships/{r_id}")).status_code == 404

    # Cross-user isolation
    client.headers.clear()
    await register_and_login(client, "graph_b@example.com")
    assert (await client.get("/api/graph")).json()["stats"]["entity_count"] == 0
    assert (await client.post("/api/graph/build", json={"document_ids": [doc_id]})).status_code == 404
    assert (await client.get(f"/api/graph/entities/{phoenix['id']}/neighbors")).status_code == 404
    assert (await client.delete(f"/api/graph/relationships/{edge['id']}")).status_code == 404


def test_deterministic_statement_extraction():
    stmts = extract_statements("Asha leads the Phoenix project. pgvector is a PostgreSQL extension.")
    pairs = {(s.subject.lower(), s.relation, s.obj.lower()) for s in stmts}
    assert ("asha", "leads", "phoenix project") in pairs
    assert ("pgvector", "is_a", "postgresql extension") in pairs
