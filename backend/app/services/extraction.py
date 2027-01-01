"""Document text extraction for PDF, DOCX, TXT, MD, CSV, XLSX with page preservation."""

import csv
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class PageText:
    page_number: int
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    assets: list[dict[str, Any]] = field(default_factory=list)


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFKC", text)
    # Strip non-printable control chars except newline and tab
    text = "".join(ch for ch in text if ch in ("\n", "\t") or unicodedata.category(ch) != "Cc")
    lines = [line.strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def detect_language(text: str) -> str:
    if not text:
        return "en"
    devanagari = sum(1 for c in text[:3000] if "\u0900" <= c <= "\u097F")
    letters = sum(1 for c in text[:3000] if c.isalpha())
    if letters and devanagari / letters > 0.2:
        return "hi"
    return "en"


def _paginate_text(text: str, chars_per_page: int = 3000) -> list[str]:
    if len(text) <= chars_per_page:
        return [text] if text.strip() else []
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + chars_per_page, n)
        if end < n:
            break_at = text.rfind("\n", start + chars_per_page // 2, end)
            if break_at > start:
                end = break_at
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        start = end
    return chunks


def _extract_pdf(
    path: Path,
    document_id: str = "",
    asset_dir: Path | None = None,
) -> list[PageText]:
    import fitz  # PyMuPDF

    from app.services.multimodal import extract_pdf_assets

    pages: list[PageText] = []
    out_dir = asset_dir or path.parent / "assets"
    with fitz.open(path) as doc:
        for idx, page in enumerate(doc, start=1):
            text = clean_text(page.get_text("text") or "")
            assets, extra = extract_pdf_assets(doc, idx - 1, page, text, document_id or path.stem, out_dir)
            combined = clean_text("\n".join(part for part in (text, extra) if part))
            ocr_used = "[OCR" in extra or any(asset.get("data", {}).get("ocr_text") for asset in assets)
            temp_keys = [a["temp_key"] for a in assets]
            pages.append(
                PageText(
                    page_number=idx,
                    text=combined,
                    metadata={
                        "page_estimated": False,
                        "ocr": ocr_used,
                        "asset_keys": temp_keys,
                        "asset_count": len(assets),
                    },
                    assets=assets,
                )
            )
    return pages


def _extract_docx(path: Path, document_id: str = "", asset_dir: Path | None = None) -> list[PageText]:
    from docx import Document as DocxDocument

    from app.services.multimodal import _table_text, extract_docx_assets

    doc = DocxDocument(str(path))
    parts: list[str] = []
    for p in doc.paragraphs:
        if p.text and p.text.strip():
            style = getattr(p.style, "name", "") if p.style else ""
            prefix = "## " if style.startswith("Heading") else ""
            parts.append(f"{prefix}{p.text.strip()}")
    for t_idx, table in enumerate(doc.tables, start=1):
        rows = [["" if c is None else " ".join(c.text.strip().split()) for c in row.cells] for row in table.rows]
        rows = [r for r in rows if any(r)]
        if rows:
            data = {"headers": rows[0][:30], "rows": [r[:30] for r in rows[1:][:100]], "row_count": max(0, len(rows) - 1)}
            parts.append(_table_text(data, f"DOCX Table #{t_idx}"))
    full = clean_text("\n".join(parts))
    pages = _paginate_text(full, 3000)
    assets, _ = extract_docx_assets(doc)
    out_dir = asset_dir or path.parent / "assets"
    page_assets: dict[int, list[dict]] = {}
    for a in assets:
        blob = a.pop("_blob", None)
        ext = a.pop("_ext", "png")
        if blob:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"{document_id or path.stem}_{a['temp_key']}.{ext}"
            out_path.write_bytes(blob)
            a["storage_path"] = str(out_path)
        # Approximate DOCX page from table order
        pnum = min(len(pages), 1 + (int(a["temp_key"].split("t")[-1]) - 1) // 3) if a["temp_key"].startswith("docx_t") else 1
        a["page_number"] = max(1, pnum)
        page_assets.setdefault(a["page_number"], []).append(a)
    return [
        PageText(
            page_number=i + 1,
            text=t,
            metadata={
                "page_estimated": True,
                "asset_keys": [a["temp_key"] for a in page_assets.get(i + 1, [])],
            },
            assets=page_assets.get(i + 1, []),
        )
        for i, t in enumerate(pages)
    ]


def _extract_text_or_md(path: Path) -> list[PageText]:
    raw = path.read_bytes()
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = raw.decode("latin-1", errors="replace")
    sections = decoded.split("\f")
    pages: list[PageText] = []
    pageno = 1
    for sec in sections:
        for part in _paginate_text(clean_text(sec), 3000):
            pages.append(PageText(page_number=pageno, text=part, metadata={"page_estimated": True}))
            pageno += 1
    return pages


def _extract_csv(path: Path) -> list[PageText]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.reader(text.splitlines())
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return []
    headers = rows[0]
    records = rows[1:] if len(rows) > 1 else rows
    lines: list[str] = []
    for idx, row in enumerate(records, start=2):
        pairs = []
        for j, val in enumerate(row):
            col = headers[j] if j < len(headers) and headers[j].strip() else f"col_{j + 1}"
            if val.strip():
                pairs.append(f"{col.strip()}: {val.strip()}")
        if pairs:
            lines.append(f"Row {idx}: " + " | ".join(pairs))
    joined = "\n".join(lines)
    from app.services.multimodal import extract_tabular_assets

    assets = extract_tabular_assets(headers, records, "CSV")
    pages = _paginate_text(joined, 3000)
    return [
        PageText(
            page_number=i + 1,
            text=t,
            metadata={"page_estimated": True, "format": "csv", "asset_keys": [a["temp_key"] for a in assets] if i == 0 else []},
            assets=assets if i == 0 else [],
        )
        for i, t in enumerate(pages)
    ]


def _extract_xlsx(path: Path) -> list[PageText]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    pages: list[PageText] = []
    try:
        for sheet_index, sheet in enumerate(wb.worksheets, start=1):
            headers: list[str] = []
            all_rows: list[list[str]] = []
            lines: list[str] = []
            for r_idx, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                vals = ["" if v is None else str(v).strip() for v in row]
                if not any(vals):
                    continue
                all_rows.append(vals)
                if r_idx == 1:
                    headers = vals
                    lines.append(f"Sheet: {sheet.title} | Columns: " + " | ".join(v for v in vals if v))
                    continue
                pairs = []
                for j, val in enumerate(vals):
                    if val:
                        col = headers[j] if j < len(headers) and headers[j] else f"col_{j + 1}"
                        pairs.append(f"{col}: {val}")
                if pairs:
                    lines.append(f"Row {r_idx}: " + " | ".join(pairs))
            if not lines:
                continue
            from app.services.multimodal import extract_tabular_assets

            assets = extract_tabular_assets(headers, all_rows[1:], "XLSX", len(pages) + 1, sheet.title)
            subpages = _paginate_text("\n".join(lines), 3000) or [""]
            for sub_idx, part in enumerate(subpages, start=1):
                pages.append(
                    PageText(
                        page_number=len(pages) + 1,
                        text=part,
                        metadata={
                            "page_estimated": True,
                            "format": "xlsx",
                            "sheet": sheet.title,
                            "sheet_index": sheet_index,
                            "subpage": sub_idx,
                            "asset_keys": [a["temp_key"] for a in assets] if sub_idx == 1 else [],
                        },
                        assets=assets if sub_idx == 1 else [],
                    )
                )
    finally:
        wb.close()
    return pages


def extract_pages(
    path: Path,
    extension: str,
    document_id: str = "",
    asset_dir: Path | None = None,
) -> list[PageText]:
    ext = extension.lower()
    if ext == ".pdf":
        pages = _extract_pdf(path, document_id, asset_dir)
    elif ext == ".docx":
        pages = _extract_docx(path, document_id, asset_dir)
    elif ext in (".txt", ".md"):
        pages = _extract_text_or_md(path)
    elif ext == ".csv":
        pages = _extract_csv(path)
    elif ext == ".xlsx":
        pages = _extract_xlsx(path)
    else:
        raise ValueError(f"Unsupported file extension: {ext}")
    non_empty = [p for p in pages if p.text.strip()]
    return non_empty
