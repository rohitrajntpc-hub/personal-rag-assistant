import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, rate_limit
from app.db.base import get_db
from app.models import ResearchReport, User
from app.services.research_service import run_research

router = APIRouter(prefix="/research", tags=["research"])


class ResearchRunRequest(BaseModel):
    question: str = Field(min_length=3, max_length=4000)
    document_ids: list[str] = Field(default_factory=list)
    include_web: bool = False
    web_approved: bool = False
    max_steps: int | None = Field(default=None, ge=1, le=12)


@router.post("/run", dependencies=[Depends(rate_limit("research_run", 10, 60))])
async def run_research_agent(
    payload: ResearchRunRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await run_research(
        db,
        user,
        payload.question,
        document_ids=payload.document_ids,
        include_web=payload.include_web,
        web_approved=payload.web_approved,
        max_steps=payload.max_steps,
    )
    execution = result["execution"]
    return {
        "execution_id": str(execution.id),
        "status": execution.status,
        "report": result["report"],
        "tool_logs": execution.tool_logs,
    }


@router.get("/reports")
async def list_reports(
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(ResearchReport)
            .where(ResearchReport.user_id == user.id)
            .order_by(ResearchReport.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "question": r.question,
            "sections": r.sections,
            "gaps": r.gaps,
            "source_count": len(r.sources),
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/reports/{report_id}")
async def get_report(
    report_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(ResearchReport).where(ResearchReport.id == report_id, ResearchReport.user_id == user.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Research report not found")
    return {
        "id": str(row.id),
        "execution_id": str(row.execution_id) if row.execution_id else None,
        "question": row.question,
        "markdown": row.markdown,
        "sections": row.sections,
        "gaps": row.gaps,
        "sources": row.sources,
        "citations": row.citations,
        "language": row.language,
        "created_at": row.created_at.isoformat(),
    }
