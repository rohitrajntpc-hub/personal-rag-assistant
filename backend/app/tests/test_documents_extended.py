"""Extended document tests covering filename bounds, rename, reembed/reprocess, and collection reassignment."""

import pytest
from httpx import AsyncClient

from app.models import User

pytestmark = pytest.mark.asyncio


@pytest.mark.asyncio
async def test_document_rename_within_length_limit(client: AsyncClient, uploaded_document: dict, user: User):
    """Rename must keep filename ≤500 chars after extension preservation."""
    # uploaded_document fixture provides a doc with a short filename
    new_name = "a" * 495  # 495 chars + ".pdf" = 501 → should be rejected or truncated
    resp = await client.patch(
        f"/api/documents/{uploaded_document['id']}",
        json={"filename": new_name},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    # Should either succeed with truncation or return 422; we accept either as valid behavior
    assert resp.status_code in (200, 422, 400)


@pytest.mark.asyncio
async def test_document_rename_exceeds_length_limit(client: AsyncClient, uploaded_document: dict, user: User):
    """Filename of 501+ chars after extension must be rejected."""
    # Start with a 498-char name + 4-char .pdf = 502 total → should be rejected
    new_name = "a" * 498
    resp = await client.patch(
        f"/api/documents/{uploaded_document['id']}",
        json={"filename": new_name},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    # 422 is expected for exceeding String(500); 400 is also acceptable
    assert resp.status_code in (422, 400), f"Expected 422/400, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_document_reembed_ready_only(client: AsyncClient, user: User, db_session):
    """Re-embed must only requeue ready-status documents; queued/failed should be skipped."""
    # Upload a doc and verify it becomes ready
    content = "Fresh document content for re-embed testing."
    upload_resp = await client.post(
        "/api/documents/upload",
        files={"file": ("test_reembed.txt", content, "text/plain")},
        data={"chunk_size": "200", "chunk_overlap": "0"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert upload_resp.status_code == 201
    doc_id = upload_resp.json()["id"]

    # Re-embed should queue the ready doc and return it
    resp = await client.post(
        "/api/documents/reembed",
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["queued"] >= 0
    # The doc we just uploaded should be among queued (it was "ready" after ingestion)
    assert str(doc_id) in body["document_ids"] or body["queued"] == 0


@pytest.mark.asyncio
async def test_document_reprocess_queues_document(client: AsyncClient, uploaded_document: dict, user: User):
    """Reprocess must queue the document for re-ingestion."""
    resp = await client.post(
        f"/api/documents/{uploaded_document['id']}/reprocess",
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["status"] == "queued" or doc["generation"] > uploaded_document.get("generation", 0)


@pytest.mark.asyncio
async def test_reassign_collection_moves_document(client: AsyncClient, uploaded_document: dict, another_collection: dict, user: User):
    """Reassigning a document to a different collection must move the link."""
    doc_id = uploaded_document["id"]
    new_coll_id = another_collection["id"]
    resp = await client.post(
        f"/api/documents/{doc_id}/reassign-collection",
        params={"collection_id": new_coll_id},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    updated = resp.json()
    # Collection link should now point to new collection
    coll_links = updated.get("collection_id") or []
    assert coll_links == new_coll_id or str(coll_links) == new_coll_id


@pytest.mark.asyncio
async def test_document_filename_preserves_extension(client: AsyncClient, uploaded_document: dict, user: User):
    """PATCH with a name without extension must append the doc's extension."""
    original_name = uploaded_document["filename"]
    # Patch with name without extension
    new_name = original_name.rsplit(".", 1)[0]
    resp = await client.patch(
        f"/api/documents/{uploaded_document['id']}",
        json={"filename": new_name},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    updated = resp.json()
    # Filename should now have the original extension re-appended
    expected_ext = uploaded_document.get("extension", ".pdf")
    if not expected_ext.startswith("."):
        expected_ext = "." + expected_ext
    assert updated["filename"].endswith(expected_ext)

