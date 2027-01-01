import asyncio
import io
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models import Document
from app.services.ingestion_service import process_document
from app.tests.conftest import register_and_login


def make_pdf_bytes(text: str) -> bytes:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def make_docx_bytes(text: str) -> bytes:
    from docx import Document as DocxDocument

    buf = io.BytesIO()
    d = DocxDocument()
    d.add_heading("Test Heading", level=1)
    d.add_paragraph(text)
    d.save(buf)
    return buf.getvalue()


def make_xlsx_bytes() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Item", "Cost"])
    ws.append(["Laptop", "75000"])
    ws.append(["Monitor", "15000"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


@pytest.mark.asyncio
async def test_parallel_duplicate_uploads_return_same_existing_document(client: AsyncClient, db_session):
    await register_and_login(client)
    payload = b"Report for concurrent upload testing with shared content."
    responses = await asyncio.gather(*[
        client.post("/api/documents/upload", files={"file": (f"duplicate-{i}.txt", payload, "text/plain")})
        for i in range(3)
    ])
    assert sorted(response.status_code for response in responses) == [201, 409, 409]
    uploaded = next(response.json() for response in responses if response.status_code == 201)
    for response in responses:
        if response.status_code == 409:
            assert response.json()["detail"]["existing_document_id"] == uploaded["id"]
    documents = (await client.get("/api/documents")).json()
    assert documents["total"] == 1
    row = await db_session.scalar(select(Document).where(Document.id == uploaded["id"]))
    stored = Path(row.storage_path)
    assert list(stored.parent.iterdir()) == [stored]


@pytest.mark.asyncio
async def test_upload_validation_and_duplicates(client: AsyncClient, deterministic_embeddings):
    await register_and_login(client)

    # Unsupported extension
    bad = await client.post("/api/documents/upload", files={"file": ("evil.exe", b"MZ1234", "application/octet-stream")})
    assert bad.status_code == 415

    # Empty file
    empty = await client.post("/api/documents/upload", files={"file": ("empty.txt", b"", "text/plain")})
    assert empty.status_code == 400

    # Valid text upload
    content = b"Project Apollo uses a teal design system. Budget is 50000 INR."
    up = await client.post("/api/documents/upload", files={"file": ("notes.txt", content, "text/plain")})
    assert up.status_code == 201, up.text
    doc = up.json()
    assert doc["status"] == "queued"
    assert doc["extension"] == ".txt"

    # Duplicate upload rejected with 409
    dup = await client.post("/api/documents/upload", files={"file": ("copy.txt", content, "text/plain")})
    assert dup.status_code == 409
    assert dup.json()["detail"]["code"] == "duplicate_document"

    # Process ingestion synchronously and verify persisted chunks/embeddings
    await process_document(doc["id"])
    detail = await client.get(f"/api/documents/{doc['id']}")
    assert detail.json()["status"] == "ready", detail.text

    prev = await client.get(f"/api/documents/{doc['id']}/preview")
    assert prev.status_code == 200
    body = prev.json()
    assert body["total_chunks"] >= 1
    assert "Apollo" in body["chunks"][0]["text"]

    # Size limit enforcement (simulate tiny max size via config setting)
    from app.core.config import settings
    orig_mb = settings.max_upload_size_mb
    orig_max = settings.max_upload_size
    try:
        settings.max_upload_size = 0.000001  # ~1048 bytes
        settings.max_upload_size_mb = 0.000001
        too_big = await client.post("/api/documents/upload", files={"file": ("big.txt", b"x" * 5000, "text/plain")})
        assert too_big.status_code == 413
    finally:
        settings.max_upload_size = orig_max
        settings.max_upload_size_mb = orig_mb


@pytest.mark.asyncio
async def test_formats_collections_and_soft_delete(client: AsyncClient, deterministic_embeddings):
    await register_and_login(client)

    # Create collection
    c = await client.post("/api/collections", json={"name": "Work", "description": "Work files"})
    assert c.status_code == 201
    col_id = c.json()["id"]

    pdf_bytes = make_pdf_bytes("Invoice 2048 total amount is 12500 rupees. Paid in March.")
    docx_bytes = make_docx_bytes("Weekly standup notes for backend engineering team.")
    xlsx_bytes = make_xlsx_bytes()
    csv_bytes = b"City,Population\nBhopal,1800000\nIndore,3200000\n"

    uploads = [
        ("invoice.pdf", pdf_bytes, "application/pdf"),
        ("standup.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("budget.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("cities.csv", csv_bytes, "text/csv"),
        ("readme.md", b"# Guide\n\nUse hybrid retrieval for best results.", "text/markdown"),
    ]
    doc_ids = []
    for fname, data, ctype in uploads:
        r = await client.post(
            "/api/documents/upload",
            files={"file": (fname, data, ctype)},
            data={"collection_id": col_id, "chunk_size": "500", "chunk_overlap": "50"},
        )
        assert r.status_code == 201, f"{fname}: {r.text}"
        did = r.json()["id"]
        doc_ids.append(did)
        await process_document(did)
        chk = await client.get(f"/api/documents/{did}")
        assert chk.json()["status"] == "ready", f"{fname} failed: {chk.json()}"

    # PDF page number preserved
    pdf_preview = await client.get(f"/api/documents/{doc_ids[0]}/preview")
    assert pdf_preview.json()["chunks"][0]["page_number"] == 1

    # Collections count and non-deletion of docs on collection delete
    cols = await client.get("/api/collections")
    assert cols.status_code == 200 and cols.json()[0]["document_count"] == len(uploads)

    await client.delete(f"/api/collections/{col_id}")
    still_there = await client.get(f"/api/documents/{doc_ids[0]}")
    assert still_there.status_code == 200

    # Rename, reprocess, delete
    ren = await client.patch(f"/api/documents/{doc_ids[0]}", json={"filename": "March Invoice"})
    assert ren.json()["filename"] == "March Invoice.pdf"

    rep = await client.post(f"/api/documents/{doc_ids[0]}/reprocess")
    assert rep.status_code == 200
    await process_document(doc_ids[0])
    assert (await client.get(f"/api/documents/{doc_ids[0]}")).json()["status"] == "ready"

    dele = await client.delete(f"/api/documents/{doc_ids[0]}")
    assert dele.status_code == 204
    assert (await client.get(f"/api/documents/{doc_ids[0]}")).status_code == 404

    listing = await client.get("/api/documents")
    assert listing.json()["total"] == len(uploads) - 1


@pytest.mark.asyncio
async def test_strict_cross_user_isolation(client: AsyncClient, deterministic_embeddings):
    await register_and_login(client, "usera@example.com")
    r = await client.post("/api/documents/upload", files={"file": ("secret.txt", b"Top secret user A data", "text/plain")})
    doc_id = r.json()["id"]
    await process_document(doc_id)
    conv = await client.post("/api/conversations", json={"title": "Private chat"})
    conv_id = conv.json()["id"]
    mem = await client.post("/api/memories", json={"content": "User A private memory"})
    mem_id = mem.json()["id"]

    # Switch to user B
    await register_and_login(client, "userb@example.com")
    assert (await client.get(f"/api/documents/{doc_id}")).status_code == 404
    assert (await client.get(f"/api/documents/{doc_id}/preview")).status_code == 404
    assert (await client.delete(f"/api/documents/{doc_id}")).status_code == 404
    assert (await client.get(f"/api/conversations/{conv_id}")).status_code == 404
    assert (await client.delete(f"/api/conversations/{conv_id}")).status_code == 404
    assert (await client.patch(f"/api/memories/{mem_id}", json={"content": "hacked"})).status_code == 404
    assert (await client.delete(f"/api/memories/{mem_id}")).status_code == 404
    assert (await client.get("/api/documents")).json()["total"] == 0
    assert (await client.get("/api/memories")).json() == []

    # Searching as user B returns nothing from user A
    s = await client.get("/api/search", params={"q": "secret"})
    assert s.status_code == 200 and s.json()["total"] == 0
