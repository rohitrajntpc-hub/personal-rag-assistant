from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class SearchResult(BaseModel):
    chunk_id: UUID
    document_id: UUID
    filename: str
    page_number: int
    snippet: str
    text: str
    score: float
    vector_score: float = 0.0
    keyword_score: float = 0.0
    created_at: datetime | None = None


class SearchResponse(BaseModel):
    query: str
    mode: str
    total: int
    results: list[SearchResult]
    took_ms: float


class SearchHistoryItem(BaseModel):
    query: str
    mode: str
    created_at: datetime


class AgentRunRequest(BaseModel):
    agent_name: str
    task: str = Field(min_length=1, max_length=4000)
    document_ids: list[str] = Field(default_factory=list)
    approved: bool = False
    extra: dict = Field(default_factory=dict)


class AgentApproveRequest(BaseModel):
    approved: bool


class AgentExecutionOut(BaseModel):
    id: UUID
    agent_name: str
    status: str
    input_data: dict
    output_data: dict
    tool_logs: list
    error_message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    created_at: datetime
