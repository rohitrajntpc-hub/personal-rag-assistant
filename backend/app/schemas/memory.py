from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

# New semantic categories plus legacy values kept for backward compatibility.
MemoryCategory = Literal[
    "preference",
    "project",
    "learning",
    "note",
    "personal_knowledge",
    "personal_note",
    "project_info",
    "learning_progress",
    "frequently_used",
    "conversation_summary",
]
MemoryStatus = Literal["pending", "approved", "archived"]


class MemoryCreate(BaseModel):
    category: MemoryCategory = "note"
    content: str = Field(min_length=2, max_length=2000)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    importance: float = Field(default=0.6, ge=0.0, le=1.0)
    status: MemoryStatus = "approved"

    @field_validator("content")
    @classmethod
    def validate_stripped_content(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Memory content must contain at least 2 non-whitespace characters")
        return cleaned


class MemoryUpdate(BaseModel):
    category: MemoryCategory | None = None
    content: str | None = Field(default=None, min_length=2, max_length=2000)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    importance: float | None = Field(default=None, ge=0.0, le=1.0)
    status: MemoryStatus | None = None

    @field_validator("content")
    @classmethod
    def validate_stripped_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Memory content must contain at least 2 non-whitespace characters")
        return cleaned


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    category: str
    content: str
    confidence: float
    importance: float = 0.5
    status: str = "approved"
    source_type: str = "manual"
    superseded_by: UUID | None = None
    keywords: list[str] = Field(default_factory=list)
    access_count: int
    last_used_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class MemoryHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    memory_id: UUID
    action: str
    old_content: str | None = None
    new_content: str | None = None
    old_category: str | None = None
    new_category: str | None = None
    note: str
    created_at: datetime


class MemorySupersedeRequest(BaseModel):
    supersedes_id: UUID
    note: str = Field(default="", max_length=500)
