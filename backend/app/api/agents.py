import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, rate_limit
from app.db.base import get_db
from app.models import AgentExecution, User
from app.schemas.search import AgentApproveRequest, AgentExecutionOut, AgentRunRequest
from app.services.agent_service import (
    SUPPORTED_AGENTS,
    get_execution,
    run_agent_execution,
)

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("")
async def list_agents(user: User = Depends(get_current_user)):
    descriptions = {
        "document_research": "Multi-query retrieval and synthesis across your documents with citations.",
        "knowledge_retrieval": "Targeted hybrid search and grounded synthesis of a specific question.",
        "conversation_summary": "Summarize a past conversation by its conversation ID.",
        "personal_productivity": "Productivity answers combining your memories and knowledge base.",
        "task_planning": "Break a goal down into actionable steps informed by your notes and preferences.",
        "web_research": "External lookup via Wikipedia's public API after explicit human approval (disabled by default).",
    }
    return [
        {
            "name": name,
            "label": label,
            "description": descriptions.get(name, ""),
            "requires_approval": name == "web_research",
        }
        for name, label in SUPPORTED_AGENTS.items()
    ]


@router.post("/run", response_model=AgentExecutionOut, dependencies=[Depends(rate_limit("agent_run", 20, 60))])
async def run_agent(
    payload: AgentRunRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        execution = await run_agent_execution(
            db,
            user.id,
            payload.agent_name,
            payload.task,
            payload.document_ids,
            payload.approved,
            payload.extra,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return execution


@router.post("/{execution_id}/approve", response_model=AgentExecutionOut)
async def approve_agent(
    execution_id: uuid.UUID,
    payload: AgentApproveRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Atomic claim prevents two concurrent approvals from running the same workflow twice.
    claimed = await db.execute(
        update(AgentExecution)
        .where(
            AgentExecution.id == execution_id,
            AgentExecution.user_id == user.id,
            AgentExecution.status == "awaiting_approval",
        )
        .values(status="running" if payload.approved else "cancelled", error_message=None)
        .returning(AgentExecution)
    )
    execution = claimed.scalar_one_or_none()
    if execution is None:
        existing = await get_execution(db, user.id, execution_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Agent execution not found")
        raise HTTPException(status_code=400, detail="Execution is not awaiting approval")
    await db.commit()
    await db.refresh(execution)

    if not payload.approved:
        execution.output_data = {**(execution.output_data or {}), "cancelled_reason": "Rejected by user"}
        execution.finished_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(execution)
        return execution

    inp = execution.input_data or {}
    return await run_agent_execution(
        db,
        user.id,
        execution.agent_name,
        str(inp.get("task", "")),
        inp.get("document_ids") or [],
        True,
        inp.get("extra") or {},
        existing=execution,
    )


@router.get("/executions", response_model=list[AgentExecutionOut])
async def list_executions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(AgentExecution)
        .where(AgentExecution.user_id == user.id)
        .order_by(AgentExecution.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(result.scalars().all())


@router.get("/executions/{execution_id}", response_model=AgentExecutionOut)
async def get_execution_detail(
    execution_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    execution = await get_execution(db, user.id, execution_id)
    if execution is None:
        raise HTTPException(status_code=404, detail="Agent execution not found")
    return execution
