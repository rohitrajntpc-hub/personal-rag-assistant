from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    title: str = Field(default="New chat", max_length=300)
    selected_document_ids: list[str] = Field(default_factory=list)


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    selected_document_ids: list[str] | None = None


class CitationOut(BaseModel):
    index: int
    document_id: str
    filename: str
    page_number: int
    chunk_id: str
    snippet: str
    score: float | None = None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: str
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    model: str = ""
    created_at: datetime


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    summary: str = ""
    model: str = ""
    selected_document_ids: list[Any] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    messages: list[MessageOut] = Field(default_factory=list)


class ConversationListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    model: str = ""
    selected_document_ids: list[Any] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
