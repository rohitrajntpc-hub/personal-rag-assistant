"""Resilience tests: SSE provider parsing, per-request provider selection, Redis coordination."""

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import func, select

from app.core.deps import RateLimiter
from app.core.locks import acquire_lock
from app.core.redis import get_redis
from app.models import Document, DocumentChunk, Embedding, User
from app.services.document_service import soft_delete_document
from app.services.ingestion_service import process_document
from app.services.llm_service import LLMService
from app.tests.conftest import register_and_login


class _FakeStreamResponse:
    def __init__(self, status_code: int, lines: list[str]):
        self.status_code = status_code
        self._lines = lines

    async def aread(self) -> bytes:
        return b"error"

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _FakeStreamClient:
    def __init__(self, lines_by_host: dict[str, list[str]], calls: list[str]):
        self._lines_by_host = lines_by_host
        self._calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def stream(self, method, url, **kwargs):
        host = "googleapis.com" if "googleapis.com" in url else "groq.com"
        self._calls.append(host)
        return _FakeStreamResponse(200, self._lines_by_host[host])


@pytest.mark.asyncio
async def test_stream_chat_parses_gemini_sse_and_honors_preferred_provider(monkeypatch):
    calls: list[str] = []
    client = _FakeStreamClient(
        {
            "googleapis.com": [
                'data: {"candidates": [{"content": {"parts": [{"text": "From "}]}}]}',
                "",
                'data: {"candidates": [{"content": {"parts": [{"text": "Gemini"}]}}]}',
            ],
            "groq.com": [
                'data: {"choices": [{"delta": {"content": "From Groq"}}]}',
                "data: [DONE]",
            ],
        },
        calls,
    )
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: client)

    svc = LLMService()
    svc.gemini_key = "fake-gemini"
    svc.groq_key = "fake-groq"
    svc.primary = "gemini"

    gen, provider, model, _ = await svc.stream_chat(
        [{"role": "user", "content": "hi"}], preferred_provider="groq"
    )
    assert provider == "groq"
    assert model == svc._provider_model("groq")
    assert svc.primary == "gemini"  # shared state untouched for concurrent requests

    events = [ev async for ev in gen]
    assert "".join(ev["text"] for ev in events if ev["type"] == "token") == "From Groq"
    assert events[-1]["provider"] == "groq"
    assert calls == ["groq.com"]

    gen2, provider2, _, _ = await svc.stream_chat([{"role": "user", "content": "hi"}])
    assert provider2 == "gemini"
    events2 = [ev async for ev in gen2]
    assert "".join(ev["text"] for ev in events2 if ev["type"] == "token") == "From Gemini"


@pytest.mark.asyncio
async def test_distributed_lock_is_exclusive_and_reusable():
    name = f"test-{uuid.uuid4()}"
    async with acquire_lock(name) as first:
        assert first is True
        async with acquire_lock(name) as second:
            assert second is False
    async with acquire_lock(name) as third:
        assert third is True


@pytest.mark.asyncio
async def test_redis_rate_limiter_is_shared_across_instances():
    if get_redis() is None:
        pytest.skip("Redis unavailable")
    redis = get_redis()
    key = f"test-{uuid.uuid4()}"
    try:
        a, b = RateLimiter(), RateLimiter()
        a.use_redis = True
        b.use_redis = True
        assert await a.check_async(key, 2, 30) is True
        assert await b.check_async(key, 2, 30) is True
        assert await a.check_async(key, 2, 30) is False
        assert await b.check_async(key, 2, 30) is False
    finally:
        await redis.delete(f"rag:rl:{key}")


@pytest.mark.asyncio
async def test_concurrent_ingestion_does_not_duplicate_chunks(client, db_session):
    await register_and_login(client)
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("concurrent.txt", b"Concurrent ingestion test content", "text/plain")},
        data={"chunk_size": "1000", "chunk_overlap": "150"},
    )
    assert up.status_code == 201, up.text
    doc_id = uuid.UUID(up.json()["id"])
    await asyncio.gather(process_document(doc_id), process_document(doc_id))

    chunks = (await db_session.execute(select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == doc_id))).scalar_one()
    vectors = (await db_session.execute(select(func.count()).select_from(Embedding).where(Embedding.document_id == doc_id))).scalar_one()
    assert chunks == vectors >= 1


@pytest.mark.asyncio
async def test_refresh_token_rotation_is_atomic(client):
    data = await register_and_login(client)
    refresh = data["refresh_token"]
    results = await asyncio.gather(
        *[client.post("/api/auth/refresh", json={"refresh_token": refresh}) for _ in range(4)]
    )
    assert sum(1 for r in results if r.status_code == 200) == 1
    assert sum(1 for r in results if r.status_code == 401) == 3


@pytest.mark.asyncio
async def test_password_reset_token_single_use_and_change_password_revokes_it(client):
    data = await register_and_login(client)
    assert data["user"]["email"] == "alice@example.com"

    forgot = await client.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    assert forgot.status_code == 200
    token = forgot.json()["debug_token"]
    assert token

    # Change password invalidates outstanding reset tokens
    changed = await client.post(
        "/api/users/me/change-password",
        json={"current_password": "Password123!", "new_password": "NewPassword123!"},
    )
    assert changed.status_code == 200
    stale = await client.post("/api/auth/reset-password", json={"token": token, "new_password": "AnotherPass123!"})
    assert stale.status_code == 400

    forgot2 = await client.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    token2 = forgot2.json()["debug_token"]
    results = await asyncio.gather(
        *[client.post("/api/auth/reset-password", json={"token": token2, "new_password": "ResetPass123!"}) for _ in range(3)]
    )
    assert sum(1 for r in results if r.status_code == 200) == 1
    assert sum(1 for r in results if r.status_code == 400) == 2


@pytest.mark.asyncio
async def test_wildcard_only_query_does_not_return_arbitrary_chunks(client, db_session):
    from app.services.retrieval_service import search_chunks

    await register_and_login(client)
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("notes.txt", b"Confidential salary numbers are 42", "text/plain")},
        data={"chunk_size": "1000", "chunk_overlap": "150"},
    )
    assert up.status_code == 201
    await process_document(uuid.UUID(up.json()["id"]))
    user_id = (await db_session.execute(select(User.id))).scalar_one()
    for q in ("%", "___", "!!!", "$$$"):
        found = await search_chunks(db_session, user_id, q, mode="keyword")
        assert found == [], f"Wildcard-only query {q!r} leaked arbitrary chunks"


@pytest.mark.asyncio
async def test_delete_during_ingestion_does_not_resurrect_chunks(client, db_session, monkeypatch):
    from app.services import ingestion_service
    from app.services.embedding_service import embedding_service

    await register_and_login(client)
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("race.txt", b"Delete during ingestion test", "text/plain")},
        data={"chunk_size": "1000", "chunk_overlap": "150"},
    )
    assert up.status_code == 201
    doc_id = uuid.UUID(up.json()["id"])

    real_embed = embedding_service.embed_texts
    called = False

    async def delete_mid_ingestion(texts):
        nonlocal called
        if not called:
            called = True
            doc = (await db_session.execute(select(Document).where(Document.id == doc_id))).scalar_one()
            await soft_delete_document(db_session, doc)
        return await real_embed(texts)

    monkeypatch.setattr(ingestion_service.embedding_service, "embed_texts", delete_mid_ingestion)
    await ingestion_service.process_document(doc_id)
    assert called
    chunks = (await db_session.execute(select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == doc_id))).scalar_one()
    vectors = (await db_session.execute(select(func.count()).select_from(Embedding).where(Embedding.document_id == doc_id))).scalar_one()
    assert chunks == 0 and vectors == 0
    doc = (await db_session.execute(select(Document).where(Document.id == doc_id))).scalar_one()
    assert doc.deleted_at is not None and doc.status == "deleted"


def test_production_requires_unique_jwt_secret():
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(environment="production", jwt_secret="change-me-in-dev-only-change-me-in-dev-only")
    assert Settings(environment="production", jwt_secret="x" * 40).jwt_secret == "x" * 40


def test_client_ip_only_trusts_forwarded_header_from_configured_proxies(monkeypatch):
    from fastapi import Request

    from app.core.config import settings
    from app.core.deps import client_ip

    monkeypatch.setattr(settings, "trusted_proxy_ips", [])
    req = Request(
        {
            "type": "http",
            "client": ("203.0.113.5", 1234),
            "headers": [(b"x-forwarded-for", b"1.2.3.4")],
        }
    )
    assert client_ip(req) == "203.0.113.5"
    monkeypatch.setattr(settings, "trusted_proxy_ips", ["203.0.113.0/24"])
    assert client_ip(req) == "1.2.3.4"


@pytest.mark.asyncio
async def test_agent_approval_claim_is_atomic(client, monkeypatch):
    from app.core.config import settings

    await register_and_login(client)
    monkeypatch.setattr(settings, "web_research_enabled", True)
    run = await client.post("/api/agents/run", json={"agent_name": "web_research", "task": "atomic approval test"})
    assert run.status_code == 200 and run.json()["status"] == "awaiting_approval"
    execution_id = run.json()["id"]
    # Reject first (atomic claim), then a second approval cannot run the same execution.
    first = await client.post(f"/api/agents/{execution_id}/approve", json={"approved": False})
    second = await client.post(f"/api/agents/{execution_id}/approve", json={"approved": True})
    assert first.status_code == 200 and first.json()["status"] == "cancelled"
    assert second.status_code == 400
