import struct
import zlib

import pytest

from app.tests.conftest import register_and_login


def _tiny_png() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x0f\x76\x6e\xff" * 4 for _ in range(4))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@pytest.mark.asyncio
async def test_structured_table_assets_and_page_provenance(client):
    await register_and_login(client, "assets_csv@example.com")
    up = await client.post(
        "/api/documents/upload",
        files={"file": ("budget.csv", b"Category,Amount\nTravel,1200\nTraining,450\n", "text/csv")},
    )
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]
    from app.services.ingestion_service import process_document

    await process_document(doc_id)
    assert (await client.get(f"/api/documents/{doc_id}")).json()["status"] == "ready"

    assets = (await client.get(f"/api/assets?document_id={doc_id}")).json()
    assert len(assets) == 1
    assert assets[0]["kind"] == "table"
    assert assets[0]["page_number"] >= 1
    assert assets[0]["data"]["headers"] == ["Category", "Amount"]
    assert assets[0]["data"]["rows"] == [["Travel", "1200"], ["Training", "450"]]
    assert assets[0]["description"].startswith("Structured")

    preview = (await client.get(f"/api/documents/{doc_id}/preview")).json()
    assert any(c["metadata"].get("asset_keys") for c in preview["chunks"])
    doc = (await client.get(f"/api/documents/{doc_id}")).json()
    assert doc["metadata"]["asset_count"] >= 1
    assert "table" in doc["metadata"]["asset_types"]

    # Cross-user isolation
    client.headers.clear()
    await register_and_login(client, "assets_other@example.com")
    assert (await client.get(f"/api/assets?document_id={doc_id}")).json() == []
    assert (await client.get(f"/api/assets/{assets[0]['id']}/file")).status_code == 404


@pytest.mark.asyncio
async def test_pdf_image_asset_and_original_file_download(client):
    import fitz

    await register_and_login(client, "assets_pdf@example.com")
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((50, 50), "Quarterly report with an embedded chart and figure.", fontsize=12)
    page.insert_image(fitz.Rect(50, 80, 150, 180), stream=_tiny_png())
    raw = pdf.tobytes()
    pdf.close()

    up = await client.post(
        "/api/documents/upload",
        files={"file": ("report.pdf", raw, "application/pdf")},
    )
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]
    from app.services.ingestion_service import process_document

    await process_document(doc_id)
    assets = (await client.get(f"/api/assets?document_id={doc_id}")).json()
    images = [a for a in assets if a["has_image"]]
    assert images, "Embedded PDF image should be extracted as an asset"
    assert images[0]["page_number"] == 1
    assert images[0]["mime_type"].startswith("image/")
    resp = await client.get(f"/api/assets/{images[0]['id']}/file")
    assert resp.status_code == 200
    assert resp.content.startswith(b"\x89PNG")
