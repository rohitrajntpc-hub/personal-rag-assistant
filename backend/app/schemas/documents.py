from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    filename: str
    content_type: str
    extension: str
    size_bytes: int
    sha256: str
    status: str
    page_count: int
    chunk_size: int
    chunk_overlap: int
    collection_id: UUID | None = None
    error_message: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class DocumentUpdate(BaseModel):
    filename: str | None = Field(default=None, min_length=1, max_length=500)
    collection_id: UUID | None = None
    metadata: dict[str, Any] | None = None


class DocumentChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    chunk_index: int
    page_number: int
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")


class DocumentPreview(BaseModel):
    document: DocumentOut
    chunks: list[DocumentChunkOut]
    total_chunks: int


class DocumentListResponse(BaseModel):
    items: list[DocumentOut]
    total: int
    page: int
    page_size: int


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str = ""


class CollectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None


class CollectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str
    created_at: datetime
    document_count: int = 0
