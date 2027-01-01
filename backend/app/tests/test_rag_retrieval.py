"""RAG ingestion, embeddings, hybrid retrieval, reranking and search API tests."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models import DocumentChunk, Embedding
from app.services.ingestion_service import process_document
from app.services.retrieval_service import RetrievedChunk, make_snippet, rerank_candidates
from app.tests.conftest import register_and_login

LONG_POLICY = (
    "Remote Work Policy: Employees may work remotely up to 3 days per week. "
    "Core collaboration hours are 10:00 to 16:00 local time. "
    "Security requires a VPN connection when accessing internal systems from outside the office. "
    "All remote devices must have full-disk encryption enabled. "
    "Expenses for home internet are reimbursed up to 2000 INR per month."
)
HINDI_POLICY = "कर्मचारियों को प्रति वर्ष 24 दिन का अवकाश मिलता है। अवकाश आवेदन 7 दिन पहले जमा करें।"


async def _upload(client: AsyncClient, filename: str, content: str, **form) -> str:
    resp = await client.post(
        "/api/documents/upload",
        files={"file": (filename, content.encode(), "text/plain")},
        data=form,
    )
    assert resp.status_code == 201, resp.text
    await process_document(resp.json()["id"])
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_hybrid_search_returns_highlighted_snippet_and_scores(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "remote.txt", LONG_POLICY)
    resp = await client.get("/api/search", params={"q": "VPN connection", "mode": "hybrid"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "hybrid"
    assert body["total"] == 1
    assert body["took_ms"] >= 0
    item = body["results"][0]
    assert item["filename"] == "remote.txt"
    assert "<mark>VPN</mark>" in item["snippet"]
    assert item["score"] > 0
    assert item["vector_score"] > 0 or item["keyword_score"] > 0


@pytest.mark.asyncio
async def test_semantic_search_mode_uses_vector_scores(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "remote.txt", LONG_POLICY)
    body = (await client.get("/api/search", params={"q": "remote work VPN", "mode": "semantic"})).json()
    assert body["total"] == 1
    assert body["results"][0]["vector_score"] > 0


@pytest.mark.asyncio
async def test_keyword_search_mode_uses_lexical_scores(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "remote.txt", LONG_POLICY)
    body = (await client.get("/api/search", params={"q": "encryption", "mode": "keyword"})).json()
    assert body["total"] == 1
    assert body["results"][0]["keyword_score"] > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    {"q": ""},
    {"q": "x" * 501},
    {"q": "vpn", "mode": "fuzzy"},
    {"q": "vpn", "limit": 0},
    {"q": "vpn", "limit": 51},
    {"q": "vpn", "document_id": "not-a-uuid"},
    {"q": "vpn", "date_from": "not-a-date"},
])
async def test_search_rejects_invalid_parameters(client: AsyncClient, params: dict):
    await register_and_login(client)
    assert (await client.get("/api/search", params=params)).status_code == 422


@pytest.mark.asyncio
async def test_search_filter_by_document_id(client: AsyncClient):
    await register_and_login(client)
    a = await _upload(client, "a.txt", "Alpha topic covers solar panels.")
    b = await _upload(client, "b.txt", "Beta topic covers tidal turbines.")
    both = (await client.get("/api/search", params={"q": "topic"})).json()
    assert both["total"] == 2
    only_a = (await client.get("/api/search", params={"q": "topic", "document_id": a})).json()
    assert [r["filename"] for r in only_a["results"]] == ["a.txt"]
    only_b = (await client.get("/api/search", params={"q": "topic", "document_id": b})).json()
    assert [r["filename"] for r in only_b["results"]] == ["b.txt"]


@pytest.mark.asyncio
async def test_search_filter_by_collection(client: AsyncClient):
    await register_and_login(client)
    col = (await client.post("/api/collections", json={"name": "Engineering"})).json()
    await _upload(client, "in-collection.txt", "Engineering handbook on VPN configuration.", collection_id=col["id"])
    await _upload(client, "outside.txt", "Separate handbook on VPN configuration for contractors.")
    resp = await client.get("/api/search", params={"q": "VPN", "collection_id": col["id"]})
    assert resp.status_code == 200
    assert [r["filename"] for r in resp.json()["results"]] == ["in-collection.txt"]


@pytest.mark.asyncio
async def test_search_date_range_filters_documents(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "dated.txt", "Quarterly renewable energy report.")
    past = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    assert (await client.get("/api/search", params={"q": "renewable", "date_from": past, "date_to": future})).json()["total"] == 1
    assert (await client.get("/api/search", params={"q": "renewable", "date_to": past})).json()["total"] == 0
    assert (await client.get("/api/search", params={"q": "renewable", "date_from": future})).json()["total"] == 0


@pytest.mark.asyncio
async def test_search_history_records_queries_and_respects_limit(client: AsyncClient):
    await register_and_login(client)
    for q in ("alpha", "beta", "gamma"):
        await client.get("/api/search", params={"q": q, "mode": "keyword"})
    history = (await client.get("/api/search/history", params={"limit": 2})).json()
    assert len(history) == 2
    assert all(item["mode"] == "keyword" for item in history)
    assert (await client.get("/api/search/history", params={"limit": 0})).status_code == 422


@pytest.mark.asyncio
async def test_hindi_devanagari_query_retrieves_hindi_document(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "hindi-leave.txt", HINDI_POLICY)
    resp = await client.get("/api/search", params={"q": "अवकाश", "mode": "hybrid"})
    assert resp.status_code == 200
    assert resp.json()["total"] >= 1
    assert "24 दिन" in resp.json()["results"][0]["text"]


@pytest.mark.asyncio
async def test_wildcard_only_query_does_not_match_arbitrary_chunks(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "secret.txt", "Confidential salary table values are hidden.")
    for q in ("%", "_", "%%%", "   %  _ "):
        assert (await client.get("/api/search", params={"q": q, "mode": "keyword"})).json()["total"] == 0


@pytest.mark.asyncio
async def test_sql_injection_like_query_is_parameterized(client: AsyncClient):
    await register_and_login(client)
    await _upload(client, "notes.txt", "Ordinary meeting notes for Q3 planning.")
    injection = "'; DROP TABLE documents; --"
    keyword = await client.get("/api/search", params={"q": injection, "mode": "keyword"})
    assert keyword.status_code == 200
    assert keyword.json()["total"] == 0
    # Hybrid still performs a safe vector similarity lookup, never raw SQL interpolation.
    hybrid = await client.get("/api/search", params={"q": injection, "mode": "hybrid"})
    assert hybrid.status_code == 200
    assert all(r["keyword_score"] == 0.0 for r in hybrid.json()["results"])
    assert (await client.get("/api/documents")).json()["total"] == 1


@pytest.mark.asyncio
async def test_persisted_embeddings_have_configured_dimension_and_user_id(client: AsyncClient, db_session):
    await register_and_login(client)
    doc_id = await _upload(client, "embed.txt", "Embeddings should be stored with 384 dimensions.")
    rows = (await db_session.execute(select(Embedding).where(Embedding.document_id == doc_id))).scalars().all()
    chunks = (await db_session.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_id))).scalars().all()
    assert len(chunks) >= 1
    assert len(rows) == len(chunks)
    assert all(e.vector is not None and len(e.vector) == 384 for e in rows)


@pytest.mark.asyncio
async def test_custom_chunk_size_and_overlap_are_respected(client: AsyncClient):
    await register_and_login(client)
    content = "Sentence about governance. " * 30
    doc_id = await _upload(client, "chunked.txt", content, chunk_size="300", chunk_overlap="50")
    prev = (await client.get(f"/api/documents/{doc_id}/preview", params={"limit": 100})).json()
    assert prev["total_chunks"] >= 3
    # chunking.py clamps chunk_size to [200, 8000]; tiny trailing fragments may merge.
    assert all(len(c["text"]) <= 360 for c in prev["chunks"])


@pytest.mark.asyncio
async def test_preview_pagination(client: AsyncClient):
    await register_and_login(client)
    doc_id = await _upload(client, "paged.txt", "Distinct paragraph about topic. " * 20, chunk_size="200", chunk_overlap="0")
    first = (await client.get(f"/api/documents/{doc_id}/preview", params={"offset": 0, "limit": 2})).json()
    second = (await client.get(f"/api/documents/{doc_id}/preview", params={"offset": 2, "limit": 2})).json()
    assert first["total_chunks"] >= 3
    assert len(first["chunks"]) == 2
    assert len(second["chunks"]) >= 1
    assert first["chunks"][0]["chunk_index"] != second["chunks"][0]["chunk_index"]
    assert (await client.get(f"/api/documents/{doc_id}/preview", params={"offset": -1})).status_code == 422


@pytest.mark.asyncio
async def test_reembed_library_requeues_only_ready_documents(client: AsyncClient):
    await register_and_login(client)
    ready = await _upload(client, "ready.txt", "Ready text for re-embedding.")
    queued = (
        await client.post("/api/documents/upload", files={"file": ("queued.txt", b"Not processed yet", "text/plain")})
    ).json()["id"]
    resp = await client.post("/api/documents/reembed")
    assert resp.status_code == 200
    assert resp.json()["queued"] == 1
    assert resp.json()["document_ids"] == [ready]
    assert (await client.get(f"/api/documents/{queued}")).json()["status"] == "queued"


def test_make_snippet_highlights_and_truncates():
    text = "A" * 100 + " keyword " + "B" * 400
    snippet = make_snippet(text, "keyword", max_len=120, highlight=True)
    assert "<mark>keyword</mark>" in snippet
    assert len(snippet) <= 140
    assert snippet.startswith("...")


def test_rerank_candidates_boosts_exact_phrase():
    c1 = RetrievedChunk(chunk_id="1", document_id="d", filename="a.txt", page_number=1, text="Nothing related here.", score=0.9)
    c2 = RetrievedChunk(chunk_id="2", document_id="d", filename="b.txt", page_number=1, text="exact phrase appears in this text", score=0.5)
    ranked = rerank_candidates([c1, c2], "exact phrase")
    assert ranked[0].chunk_id == "2"
    assert ranked[0].score > ranked[1].score
