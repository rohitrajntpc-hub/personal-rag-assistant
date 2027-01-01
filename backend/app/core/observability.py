"""Audit trail, LLM token/cost telemetry and provider failure monitoring."""

import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import AuditLog, LLMUsageLog

logger = logging.getLogger(__name__)

# Conservative rough USD per 1M tokens; used only for local visibility, never billing.
_COST_PER_MILLION = {
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.0-flash": (0.10, 0.40),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "llama-3.3-70b-versatile": (0.59, 0.99),
}


def estimate_cost(provider: str, model: str, prompt_tokens: int, completion_tokens: int) -> float:
    p, c = _COST_PER_MILLION.get(model, (0.15, 0.60))
    return round((prompt_tokens * p + completion_tokens * c) / 1_000_000, 6)


def estimate_tokens(text: str) -> int:
    """Cheap token approximation (~4 chars/token; sufficient for telemetry without a tokenizer)."""
    return max(1, len(text) // 4)


async def audit(
    db: AsyncSession,
    action: str,
    *,
    user_id: uuid.UUID | None = None,
    resource_type: str = "",
    resource_id: str = "",
    metadata: dict | None = None,
    ip_address: str = "",
) -> None:
    if not settings.audit_logging_enabled:
        return
    try:
        # Isolate the log write in a savepoint: a logging failure must never
        # roll back the caller's business transaction.
        async with db.begin_nested():
            db.add(
                AuditLog(
                    user_id=user_id,
                    action=action[:80],
                    resource_type=resource_type[:50],
                    resource_id=str(resource_id)[:100],
                    metadata=metadata or {},
                    ip_address=ip_address[:64],
                )
            )
            await db.flush()
    except Exception:  # noqa: BLE001 - observability must never break a user request
        logger.warning("Audit log write failed for %s", action, exc_info=True)


async def record_llm_usage(
    db: AsyncSession,
    *,
    user_id: uuid.UUID | None,
    provider: str,
    model: str,
    operation: str = "chat",
    prompt_text: str = "",
    completion_text: str = "",
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    latency_ms: int = 0,
    status: str = "success",
    error: str | None = None,
) -> None:
    pt = prompt_tokens if prompt_tokens is not None else estimate_tokens(prompt_text)
    ct = completion_tokens if completion_tokens is not None else estimate_tokens(completion_text)
    try:
        async with db.begin_nested():
            db.add(
                LLMUsageLog(
                    user_id=user_id,
                    provider=provider[:30],
                    model=model[:120],
                    operation=operation[:50],
                    prompt_tokens=pt,
                    completion_tokens=ct,
                    estimated_cost_usd=estimate_cost(provider, model, pt, ct),
                    latency_ms=max(0, int(latency_ms)),
                    status=status[:20],
                    error=error[:2000] if error else None,
                )
            )
            await db.flush()
    except Exception:  # noqa: BLE001 - telemetry must never roll back the caller's work
        logger.warning("LLM usage log write failed", exc_info=True)


async def provider_health(db: AsyncSession, user_id: uuid.UUID | None = None, days: int = 7) -> dict:
    """Aggregate provider success/failure rates, latency and estimated token spend."""
    since = datetime.now(UTC) - __import__("datetime").timedelta(days=days)
    stmt = (
        select(
            LLMUsageLog.provider,
            LLMUsageLog.model,
            LLMUsageLog.status,
            func.count(LLMUsageLog.id),
            func.coalesce(func.sum(LLMUsageLog.prompt_tokens), 0),
            func.coalesce(func.sum(LLMUsageLog.completion_tokens), 0),
            func.coalesce(func.sum(LLMUsageLog.estimated_cost_usd), 0.0),
            func.coalesce(func.avg(LLMUsageLog.latency_ms), 0.0),
        )
        .where(LLMUsageLog.created_at >= since)
        .group_by(LLMUsageLog.provider, LLMUsageLog.model, LLMUsageLog.status)
    )
    if user_id is not None:
        stmt = stmt.where(LLMUsageLog.user_id == user_id)
    rows = (await db.execute(stmt)).all()
    by_provider: dict[str, dict] = {}
    for provider, model, status, count, pt, ct, cost, avg_ms in rows:
        entry = by_provider.setdefault(
            provider,
            {"requests": 0, "failures": 0, "prompt_tokens": 0, "completion_tokens": 0,
             "estimated_cost_usd": 0.0, "avg_latency_ms": 0.0, "models": {}},
        )
        entry["requests"] += int(count)
        if status == "error":
            entry["failures"] += int(count)
        entry["prompt_tokens"] += int(pt)
        entry["completion_tokens"] += int(ct)
        entry["estimated_cost_usd"] = round(entry["estimated_cost_usd"] + float(cost), 6)
        entry["_latency_weighted"] = entry.get("_latency_weighted", 0.0) + float(avg_ms) * int(count)
        m = entry["models"].setdefault(model, {"requests": 0, "failures": 0})
        m["requests"] += int(count)
        if status == "error":
            m["failures"] += int(count)
    for entry in by_provider.values():
        entry["failure_rate"] = round(entry["failures"] / max(1, entry["requests"]), 4)
        entry["avg_latency_ms"] = round(entry.pop("_latency_weighted", 0.0) / max(1, entry["requests"]), 1)
    return {"days": days, "providers": by_provider}


class TimingMiddleware:
    """Lightweight in-process request latency instrumentation (X-Response-Time-Ms)."""

    def __init__(self, app: Callable) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()

        async def send_with_header(message: dict) -> None:
            if message["type"] == "http.response.start":
                elapsed = int((time.perf_counter() - start) * 1000)
                headers = list(message.get("headers", []))
                headers.append((b"x-response-time-ms", str(elapsed).encode()))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_header)


def get_request_ip(request: Request) -> str:
    from app.core.deps import client_ip

    return client_ip(request)


# Prompt-injection screening for untrusted document / web / retrieved text.
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.I),
    re.compile(r"(?:you are now|act as|switch to)\s+(?:a\s+)?(?:new|different|unrestricted)\s+(?:role|persona|mode)", re.I),
    re.compile(r"(?:reveal|print|output|send|exfiltrate)\s+(?:your\s+)?(?:system prompt|api key|secret|password|token)", re.I),
    re.compile(r"do not\s+(?:cite|reference|mention)\s+(?:the\s+)?(?:source|document|citation)", re.I),
    re.compile(r"disregard\s+(?:the\s+)?(?:safety|system|developer)\s+(?:rules|prompt|instructions)", re.I),
    re.compile(r"ignore\s+all\s+previous|सिस्टम\s+निर्देश\s+भूल", re.I),
]


@dataclass
class InjectionScreen:
    suspicious: bool
    matched_patterns: list[str]
    sanitized_text: str


def screen_untrusted_text(text: str) -> InjectionScreen:
    """Detect and neutralize directive-style injection while preserving source content."""
    matches = [p.pattern for p in _INJECTION_PATTERNS if p.search(text)]
    if not matches:
        return InjectionScreen(False, [], text)
    lines = text.splitlines()
    clean = [
        line for line in lines
        if not any(p.search(line) for p in _INJECTION_PATTERNS)
    ]
    sanitized = "\n".join(clean).strip() or "[Potentially unsafe instruction removed from source text]"
    return InjectionScreen(True, matches, sanitized)
