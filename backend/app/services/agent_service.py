"""Execution & persistence layer for LangGraph agent workflows."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import build_agent_graph
from app.core.config import settings
from app.models import AgentExecution

SUPPORTED_AGENTS = {
    "document_research": "Document Research",
    "knowledge_retrieval": "Knowledge Retrieval",
    "conversation_summary": "Conversation Summarization",
    "personal_productivity": "Personal Productivity",
    "task_planning": "Task Planning",
    "web_research": "Web Research (Wikipedia; requires approval & enabling)",
}


async def run_agent_execution(
    db: AsyncSession,
    user_id: uuid.UUID,
    agent_name: str,
    task: str,
    document_ids: list[str] | None = None,
    approved: bool = False,
    extra: dict | None = None,
    existing: AgentExecution | None = None,
) -> AgentExecution:
    if agent_name not in SUPPORTED_AGENTS:
        raise ValueError(
            f"Unknown agent '{agent_name}'. Supported: {', '.join(SUPPORTED_AGENTS)}"
        )
    now = datetime.now(UTC)
    if existing is None:
        execution = AgentExecution(
            user_id=user_id,
            agent_name=agent_name,
            input_data={
                "task": task,
                "document_ids": document_ids or [],
                "extra": extra or {},
            },
            status="running",
            started_at=now,
        )
        db.add(execution)
        await db.commit()
        await db.refresh(execution)
    else:
        execution = existing
        execution.status = "running"
        execution.error_message = None
        await db.commit()

    state = {
        "agent_name": agent_name,
        "task": task,
        "user_id": str(user_id),
        "document_ids": document_ids or [],
        "extra": extra or {},
        "approved": approved,
        "iterations": 0,
        "max_iterations": settings.agent_max_iterations,
        "tool_logs": [],
        "findings": [],
    }
    graph = build_agent_graph(agent_name)
    try:
        result = await graph.ainvoke(state)
        if result.get("awaiting_approval"):
            execution.status = "awaiting_approval"
            execution.output_data = {"pending_action": result.get("pending_action")}
        elif result.get("error") or result.get("output", {}).get("error"):
            execution.status = "failed"
            execution.error_message = result.get("error") or result["output"]["error"]
        else:
            execution.status = "completed"
        execution.tool_logs = result.get("tool_logs", [])
        execution.output_data = {**execution.output_data, **(result.get("output") or {})}
        execution.finished_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(execution)
        return execution
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        execution.status = "failed"
        execution.error_message = str(exc)[:1000]
        execution.finished_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(execution)
        return execution


async def get_execution(
    db: AsyncSession, user_id: uuid.UUID, execution_id: uuid.UUID
) -> AgentExecution | None:
    result = await db.execute(
        select(AgentExecution).where(
            AgentExecution.id == execution_id, AgentExecution.user_id == user_id
        )
    )
    return result.scalar_one_or_none()
