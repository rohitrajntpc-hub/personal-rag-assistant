import pytest
from httpx import AsyncClient

from app.services.ingestion_service import process_document
from app.services.llm_service import LLMError, llm_service
from app.tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_agents_run_logging_loop_limits_and_approval(client: AsyncClient, deterministic_embeddings, monkeypatch):
    await register_and_login(client)
    r = await client.post(
        "/api/documents/upload",
        files={"file": ("project.txt", b"The Orion project deadline is December 15. Team size is 7 engineers.", "text/plain")},
    )
    await process_document(r.json()["id"])

    agents = await client.get("/api/agents")
    assert agents.status_code == 200 and len(agents.json()) >= 5

    # Run document research agent (LLM offline -> honest extractive synthesis + real citations)
    run = await client.post("/api/agents/run", json={"agent_name": "document_research", "task": "What is the Orion project deadline?"})
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "completed", body
    assert "answer" in body["output_data"]
    assert body["output_data"]["iterations"] <= body["output_data"]["loop_limit"]
    assert len(body["tool_logs"]) >= 1
    assert len(body["output_data"]["citations"]) >= 1
    exec_id = body["id"]

    # Task planning uses memory + retrieval
    plan = await client.post("/api/agents/run", json={"agent_name": "task_planning", "task": "Plan Orion launch milestones"})
    assert plan.status_code == 200 and plan.json()["status"] == "completed"

    # Invalid agent rejected
    bad = await client.post("/api/agents/run", json={"agent_name": "unknown_agent", "task": "hi"})
    assert bad.status_code == 400

    # Web research is disabled by default -> fails cleanly without making external calls
    web = await client.post("/api/agents/run", json={"agent_name": "web_research", "task": "latest AI news"})
    assert web.status_code == 200 and web.json()["status"] == "failed"

    # When enabled, human approval is required before executing
    from app.core.config import settings

    monkeypatch.setattr(settings, "web_research_enabled", True)
    web2 = await client.post("/api/agents/run", json={"agent_name": "web_research", "task": "latest AI news"})
    assert web2.status_code == 200 and web2.json()["status"] == "awaiting_approval"
    exec2 = web2.json()["id"]

    # Reject approval -> cancelled
    rej = await client.post(f"/api/agents/{exec2}/approve", json={"approved": False})
    assert rej.status_code == 200 and rej.json()["status"] == "cancelled"

    # Create a private conversation owned by first user
    conv_resp = await client.post("/api/conversations", json={"title": "Secret conv"})
    secret_conv_id = conv_resp.json()["id"]

    # Another user cannot view/approve execution or read conversation via conversation_summary agent
    await register_and_login(client, "intruder@example.com")
    assert (await client.get(f"/api/agents/executions/{exec_id}")).status_code == 404
    assert (await client.post(f"/api/agents/{exec2}/approve", json={"approved": True})).status_code == 404
    summary_try = await client.post(
        "/api/agents/run",
        json={"agent_name": "conversation_summary", "task": secret_conv_id},
    )
    assert summary_try.status_code == 200 and summary_try.json()["status"] == "failed"


@pytest.mark.asyncio
async def test_agent_uses_cited_passages_during_provider_outage(client: AsyncClient, monkeypatch):
    await register_and_login(client)
    upload = await client.post(
        "/api/documents/upload",
        files={"file": ("policy.txt", b"The fictional Acme renewal period is 45 days.", "text/plain")},
    )
    assert upload.status_code == 201, upload.text
    await process_document(upload.json()["id"])

    async def unavailable(*args, **kwargs):
        raise LLMError("The AI provider is temporarily unavailable.")

    monkeypatch.setattr(llm_service, "is_configured", lambda: True)
    monkeypatch.setattr(llm_service, "complete", unavailable)
    response = await client.post(
        "/api/agents/run",
        json={"agent_name": "document_research", "task": "What is the Acme renewal period?"},
    )
    assert response.status_code == 200, response.text
    execution = response.json()
    assert execution["status"] == "completed", execution
    assert execution["output_data"]["synthesis_mode"] == "extractive"
    assert "45 days" in execution["output_data"]["answer"]
    assert execution["output_data"]["citations"]
    assert any(log["tool"] == "llm_complete" and log["status"] == "error" for log in execution["tool_logs"])
