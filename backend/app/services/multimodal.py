"""Multimodal extraction: tables, charts, images and OCR with original page/bbox provenance."""

import base64
import io
import logging
from pathlib import Path
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_MIME_EXT = {
    "png": "image/png", "jpeg": "image/jpeg", "jpg": "image/jpeg",
    "bmp": "image/bmp", "tiff": "image/tiff", "webp": "image/webp",
}


def _safe_bbox(bbox: Any) -> list[float] | None:
    if not bbox or len(bbox) != 4:
        return None
    try:
        return [round(float(v), 1) for v in bbox]
    except (TypeError, ValueError):
        return None


def _ocr_image(image_bytes: bytes) -> str:
    if settings.ocr_provider == "none":
        return ""
    try:
        if settings.ocr_provider == "pymupdf":
            import fitz

            pix = fitz.Pixmap(image_bytes)
            if pix.alpha:
                pix = fitz.Pixmap(pix, 0)
            if pix.n != 3:
                pix = fitz.Pixmap(fitz.csRGB, pix)
            with fitz.open("pdf", pix.pdfocr_tobytes(language="eng+hin", tessdata=settings.ocr_tessdata_dir)) as ocr:
                return " ".join(ocr[0].get_text().split())[:2000]
        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            return " ".join((pytesseract.image_to_string(img, lang="eng+hin") or "").split())[:2000]
    except Exception as exc:  # noqa: BLE001 - OCR binary may not be installed
        logger.info("Optional OCR unavailable: %s", exc)
        return ""


async def describe_image_with_gemini(image_bytes: bytes, mime_type: str) -> str:
    """Optional vision description via configured Gemini key; never called if vision_provider=none."""
    if settings.vision_provider != "gemini" or not settings.gemini_api_key.strip():
        return ""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
    payload = {
        "contents": [{
            "parts": [
                {"text": "Describe this document image, chart or diagram concisely in 2-3 factual sentences, including visible labels, axes and numbers. Do not speculate."},
                {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image_bytes).decode("ascii")}},
            ]
        }],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 300},
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as client:
            resp = await client.post(url, json=payload, headers={"x-goog-api-key": settings.gemini_api_key.strip()})
        if resp.status_code >= 400:
            logger.warning("Gemini vision HTTP %s", resp.status_code)
            return ""
        parts = (resp.json().get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return " ".join(p.get("text", "") for p in parts).strip()[:1500]
    except Exception as exc:  # noqa: BLE001
        logger.info("Vision description unavailable: %s", exc)
        return ""


def _caption_from_lines(text: str) -> str:
    for line in text.splitlines():
        if any(k in line.lower() for k in ("figure", "chart", "graph", "diagram", "चित्र", "ग्राफ", "तालिका")):
            return " ".join(line.split())[:250]
    return ""


def _table_to_rows(table: Any) -> dict:
    raw = table.extract() or []
    rows = [["" if c is None else " ".join(str(c).split()) for c in row] for row in raw]
    rows = [r for r in rows if any(r)]
    if not rows:
        return {}
    headers = rows[0]
    data_rows = rows[1:] if len(rows) > 1 else []
    return {"headers": headers[:30], "rows": [r[:30] for r in data_rows[:100]], "row_count": len(data_rows)}


def _table_text(data: dict, label: str) -> str:
    headers = data.get("headers") or []
    lines = [f"[{label}] " + " | ".join(headers)] if headers else [f"[{label}]"]
    for row in data.get("rows") or []:
        lines.append(" | ".join(row))
    return "\n".join(lines)


def extract_pdf_assets(
    doc: Any, page_index: int, page: Any, page_text: str, document_id: str, asset_dir: Path
) -> tuple[list[dict], str]:
    """Extract tables, charts and images from one PDF page, returning assets + searchable text."""
    assets: list[dict] = []
    extra_lines: list[str] = []
    page_num = page_index + 1
    # Use the line-based table finder only when the page contains vector paths.
    try:
        drawings = page.get_cdrawings()
    except Exception:
        drawings = None
    scan_candidate = len(page_text.strip()) < 40 and settings.ocr_provider != "none"
    try:
        infos = page.get_image_info(xrefs=True) if scan_candidate or page.get_images() else []
    except Exception:
        infos = []

    if scan_candidate and (infos or drawings):
        try:
            if settings.ocr_provider == "pymupdf":
                ocr_page = page.get_textpage_ocr(
                    language="eng+hin", dpi=150, full=True, tessdata=settings.ocr_tessdata_dir,
                )
                ocr = " ".join((page.get_text(textpage=ocr_page) or "").split())[:4000]
            else:
                ocr = _ocr_image(page.get_pixmap(dpi=150).tobytes("png"))
            if ocr:
                extra_lines.append(f"[OCR p.{page_num}] {ocr}")
        except Exception as exc:
            logger.info("Page OCR skipped: %s", exc)

    # Structured tables
    try:
        tables = page.find_tables().tables if drawings != [] else []
        for t_idx, table in enumerate(tables, start=1):
            data = _table_to_rows(table)
            if not data:
                continue
            bbox = _safe_bbox(getattr(table, "bbox", None))
            key = f"p{page_num}_t{t_idx}"
            caption = _caption_from_lines(page_text)
            desc = f"Table {t_idx} on page {page_num}: {len(data.get('headers', []))} columns, {data.get('row_count', 0)} rows."
            if caption:
                desc += f" Caption: {caption}"
            assets.append({
                "temp_key": key, "kind": "table", "page_number": page_num,
                "description": desc, "bbox": bbox, "data": data,
                "storage_path": None, "mime_type": None,
            })
            extra_lines.append(_table_text(data, f"Table p.{page_num} #{t_idx}"))
    except Exception as exc:  # noqa: BLE001 - PyMuPDF table finder may fail on complex layouts
        logger.info("Table extraction skipped on page %s: %s", page_num, exc)

    # Images / diagrams / charts
    for i_idx, info in enumerate(infos[:20], start=1):
        xref = info.get("xref", 0)
        if not xref:
            continue
        try:
            extracted = doc.extract_image(xref)
            raw = extracted.get("image")
            ext = (extracted.get("ext") or "png").lower()
            if not raw:
                continue
            asset_dir.mkdir(parents=True, exist_ok=True)
            out = asset_dir / f"{document_id}_p{page_num}_i{i_idx}.{ext}"
            out.write_bytes(raw)
            mime = _MIME_EXT.get(ext, "application/octet-stream")
            bbox = _safe_bbox(info.get("bbox"))
            ocr_text = _ocr_image(raw)
            caption = _caption_from_lines(page_text)
            kind = "chart" if any(
                k in caption.lower() for k in ("chart", "graph", "चार्ट", "ग्राफ")
            ) or any(k in ocr_text.lower() for k in ("chart", "graph", "axis")) else "image"
            # Vision description is async; handled via caller hook if enabled.
            desc_parts = [f"Image {i_idx} on page {page_num} ({extracted.get('width', '?')}x{extracted.get('height', '?')}, {ext})."]
            if caption:
                desc_parts.append(f"Caption: {caption}")
            if ocr_text:
                desc_parts.append(f"OCR text: {ocr_text[:800]}")
            key = f"p{page_num}_i{i_idx}"
            assets.append({
                "temp_key": key, "kind": kind, "page_number": page_num,
                "description": " ".join(desc_parts)[:2000], "bbox": bbox,
                "data": {"ocr_text": ocr_text[:2000], "caption": caption, "width": extracted.get("width"), "height": extracted.get("height")},
                "storage_path": str(out), "mime_type": mime,
                "vision_pending": bool(settings.vision_provider == "gemini" and settings.gemini_api_key.strip()),
                "image_bytes": raw,
            })
            extra_lines.append(f"[{kind.capitalize()} p.{page_num} #{i_idx}] " + " ".join(desc_parts)[:800])
        except Exception as exc:  # noqa: BLE001
            logger.info("Image extraction skipped on page %s image %s: %s", page_num, i_idx, exc)
    return assets, "\n".join(extra_lines)


def extract_docx_assets(doc: Any) -> tuple[list[dict], dict[str, list[dict]]]:
    """Return structured table/image assets and a map of page -> assets."""
    assets: list[dict] = []
    for t_idx, table in enumerate(getattr(doc, "tables", []), start=1):
        rows = [["" if c is None else " ".join(c.text.strip().split()) for c in row.cells] for row in table.rows]
        rows = [r for r in rows if any(r)]
        if not rows:
            continue
        data = {"headers": rows[0][:30], "rows": [r[:30] for r in rows[1:][:100]], "row_count": max(0, len(rows) - 1)}
        assets.append({
            "temp_key": f"docx_t{t_idx}", "kind": "table", "page_number": 1,
            "description": f"DOCX Table {t_idx}: {len(data['headers'])} columns, {data['row_count']} rows.",
            "bbox": None, "data": data, "storage_path": None, "mime_type": None,
        })
    for s_idx, shape in enumerate(getattr(doc, "inline_shapes", []), start=1):
        ext = "png"
        blob: bytes | None = None
        try:
            r_id = shape._inline.graphic.graphicData.pic.blipFill.blip.embed
            part = doc.part.related_parts.get(r_id)
            if part is not None:
                blob = part.blob
                ext = (part.partname.suffix or ".png").lstrip(".").lower()
        except Exception:  # noqa: BLE001
            pass
        assets.append({
            "temp_key": f"docx_i{s_idx}", "kind": "image", "page_number": 1,
            "description": f"Inline image {s_idx} in DOCX document ({shape.width // 914400 if shape.width else '?'}x{shape.height // 914400 if shape.height else '?'} inches).",
            "bbox": None, "data": {"width": shape.width, "height": shape.height},
            "storage_path": None, "mime_type": _MIME_EXT.get(ext),
            "_blob": blob, "_ext": ext,
        })
    return assets, {}


def extract_tabular_assets(
    headers: list[str], rows: list[list[str]], source: str, page_number: int = 1, sheet: str = ""
) -> list[dict]:
    clean_headers = [str(h or "").strip() for h in headers][:30]
    clean_rows = [[str(c or "").strip() for c in r][:30] for r in rows[:100]]
    if not clean_headers and not clean_rows:
        return []
    title = f"{source} ({sheet})" if sheet else source
    return [{
        "temp_key": f"{source.lower()}_p{page_number}",
        "kind": "table",
        "page_number": page_number,
        "description": f"Structured {title} table, page {page_number}: {len(clean_rows)} rows, {len(clean_headers)} columns.",
        "bbox": None,
        "data": {"headers": clean_headers, "rows": clean_rows, "row_count": len(clean_rows), "sheet": sheet},
        "storage_path": None,
        "mime_type": None,
    }]
