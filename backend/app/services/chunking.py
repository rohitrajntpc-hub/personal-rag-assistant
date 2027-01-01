"""Configurable intelligent chunking with metadata preservation."""

from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.services.extraction import PageText


@dataclass
class ChunkData:
    chunk_index: int
    page_number: int
    text: str
    token_count: int
    metadata: dict


def chunk_pages(
    pages: list[PageText],
    chunk_size: int = 1000,
    chunk_overlap: int = 150,
    extra_metadata: dict | None = None,
) -> list[ChunkData]:
    chunk_size = max(200, min(int(chunk_size), 8000))
    chunk_overlap = max(0, min(int(chunk_overlap), chunk_size // 2))

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", "! ", "? ", "; ", " ", ""],
        length_function=len,
    )
    result: list[ChunkData] = []
    idx = 0
    extra_metadata = extra_metadata or {}
    for page in pages:
        if not page.text.strip():
            continue
        pieces = splitter.split_text(page.text)
        for piece in pieces:
            piece = piece.strip()
            if len(piece) < 20 and result and result[-1].page_number == page.page_number:
                # Merge tiny trailing fragment into previous chunk on same page
                prev = result[-1]
                prev.text = f"{prev.text} {piece}".strip()
                prev.token_count = max(1, len(prev.text) // 4)
                continue
            if not piece:
                continue
            meta = {
                **page.metadata,
                **extra_metadata,
                "page_number": page.page_number,
                "char_length": len(piece),
            }
            result.append(
                ChunkData(
                    chunk_index=idx,
                    page_number=page.page_number,
                    text=piece,
                    token_count=max(1, len(piece) // 4),
                    metadata=meta,
                )
            )
            idx += 1
    return result
