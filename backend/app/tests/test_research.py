import pytest

from app.tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_research_run_creates_report_and_isolated(client):
    from app.services.ingestion_service import process_document

    await register_and_login(client, "research_a@example.com")
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("policy.txt", b"VPN access requires manager approval and takes 2 business days.", "text/plain")},
    )
    assert up.status_code == 201
    await process_document(up.json()["id"])

    run = await client.post(
        "/api/research/run",
        json={"question": "How long does VPN access take and what is required?"},
    )
    assert run.status_code == 200, run.text
    data = run.json()
    assert data["status"] in {"completed", "partial"}
    assert data["report"]["id"]
    assert "VPN" in data["report"]["markdown"] or "vpn" in data["report"]["markdown"].lower()
    assert data["report"]["citations"]
    assert data["report"]["verification"]["evidence"]

    rid = data["report"]["id"]
    detail = await client.get(f"/api/research/reports/{rid}")
    assert detail.status_code == 200
    listing = (await client.get("/api/research/reports")).json()
    assert any(r["id"] == rid for r in listing)

    # isolation
    client.headers.clear()
    await register_and_login(client, "research_b@example.com")
    assert (await client.get(f"/api/research/reports/{rid}")).status_code == 404
    assert (await client.get("/api/research/reports")).json() == []


@pytest.mark.asyncio
async def test_research_web_requires_approval_and_config(client):
    await register_and_login(client, "research_web@example.com")
    run = await client.post(
        "/api/research/run",
        json={"question": "What is pgvector?", "include_web": True, "web_approved": False},
    )
    assert run.status_code == 200
    data = run.json()
    assert data["status"] == "awaiting_approval"
    assert data["report"]["verification"]["information_unavailable"] in {True, False}
    assert any("approval" in (g.lower()) or "disabled" in g.lower() or "web" in g.lower() for g in data["report"]["gaps"] + [str(data["tool_logs"])])
