"""Tests for ingestion recovery, library re-embedding, and voice-related resilience."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.main import app, lifespan
from app.models import Document
from app.tests.conftest import register_and_login


async def test_reembed_library_only_requeues_owned_ready_documents(client, db_session):
    await register_and_login(client)
    content = b"Annual leave is 24 days per year."
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("leave.txt", content, "text/plain")},
        data={"chunk_size": "1000", "chunk_overlap": "150"},
    )
    assert up.status_code == 201, up.text
    ready_id = uuid.UUID(up.json()["id"])

    up2 = await client.post(
        "/api/documents/upload",
        files={"file": ("other.txt", b"Other content", "text/plain")},
        data={"chunk_size": "1000", "chunk_overlap": "150"},
    )
    assert up2.status_code == 201, up2.text
    failed_id = uuid.UUID(up2.json()["id"])

    doc = (await db_session.execute(select(Document).where(Document.id == ready_id))).scalar_one()
    doc.status = "ready"
    failed_doc = (await db_session.execute(select(Document).where(Document.id == failed_id))).scalar_one()
    failed_doc.status = "failed"
    failed_doc.error_message = "Previous extraction error"
    await db_session.commit()

    resp = await client.post("/api/documents/reembed")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["queued"] == 1
    assert str(ready_id) in body["document_ids"]
    assert str(failed_id) not in body["document_ids"]

    await db_session.refresh(failed_doc)
    assert failed_doc.status == "failed"
    assert failed_doc.error_message == "Previous extraction error"

    # Another user's re-embed call must not touch this workspace
    await register_and_login(client, email="bob@example.com")
    other = await client.post("/api/documents/reembed")
    assert other.status_code == 200
    assert other.json()["queued"] == 0
    assert settings.embedding_dim == 384


async def test_lifespan_recovers_interrupted_ingestion(client, db_session, monkeypatch):
    await register_and_login(client)
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("interrupted.txt", b"Uploaded before restart", "text/plain")},
        data={"chunk_size": "1000", "chunk_overlap": "150"},
    )
    assert up.status_code == 201, up.text
    doc_id = uuid.UUID(up.json()["id"])
    doc = (await db_session.execute(select(Document).where(Document.id == doc_id))).scalar_one()
    doc.status = "processing"
    doc.updated_at = datetime.now(UTC) - timedelta(minutes=10)
    await db_session.commit()

    captured: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.services.ingestion_service.schedule_ingestion",
        lambda document_id: captured.append(document_id),
    )

    async with lifespan(app):
        pass

    assert doc_id in captured


async def test_production_password_reset_requires_smtp_and_sends_email(client, monkeypatch):
    from app.core import config as config_module
    from app.core.config import settings

    await client.post(
        "/api/auth/register", json={"email": "prod@example.com", "password": "OldPassword1"}
    )

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "smtp_from", "")
    unconfigured = await client.post("/api/auth/forgot-password", json={"email": "prod@example.com"})
    assert unconfigured.status_code == 503
    assert "not configured" in unconfigured.json()["detail"]

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    monkeypatch.setattr(settings, "app_base_url", "https://app.example.com")
    monkeypatch.setattr(
        "app.api.auth._send_reset_email",
        lambda to_email, token: sent.append((to_email, token)),
    )
    ok = await client.post("/api/auth/forgot-password", json={"email": "prod@example.com"})
    assert ok.status_code == 200
    assert ok.json().get("debug_token") is None
    assert len(sent) == 1
    assert sent[0][0] == "prod@example.com"
    assert len(sent[0][1]) >= 32

    reset = await client.post(
        "/api/auth/reset-password",
        json={"token": sent[0][1], "new_password": "NewPassword9"},
    )
    assert reset.status_code == 200
    assert config_module.settings is settings


async def test_hindi_keyword_search(client):
    from app.services.ingestion_service import process_document

    await register_and_login(client)
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("hindi-policy.txt", "वार्षिक अवकाश नीति: कर्मचारियों को 24 दिन अवकाश मिलता है।".encode(), "text/plain")},
        data={"chunk_size": "1000", "chunk_overlap": "150"},
    )
    assert up.status_code == 201, up.text
    await process_document(uuid.UUID(up.json()["id"]))

    res = await client.get(
        "/api/search",
        params={"q": "वार्षिक अवकाश", "mode": "keyword", "limit": 5},
    )
    assert res.status_code == 200, res.text
    results = res.json()["results"]
    assert len(results) >= 1
    assert "वार्षिक अवकाश" in results[0]["snippet"] or " वार्षिक अवकाश " in f" {results[0]['text']} "
