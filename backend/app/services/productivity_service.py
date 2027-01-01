"""Productivity: action-item extraction, daily/weekly briefings, study planning."""

import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.text_utils import date_facts, has_action_cue, sentences
from app.models import ActionItem, Briefing, Conversation, Document, Memory, Message, UsageLog

_ACTION_LINE = re.compile(
    r"^(?:[-*]|\d+[.)])?\s*(?:please\s+)?(?P<text>(?:need to|must|should|todo|action:?|follow up|submit|prepare|review|complete|send|schedule|approve|verify|update|finish|deliver|करना है|करें|जमा करें)[^.!?\n]{3,220})",
    re.I,
)


def extract_action_items(text: str, limit: int = 10) -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    lines = [part for line in (text or "").splitlines() for part in line.split(";")]
    for line in lines:
        m = _ACTION_LINE.search(line.strip())
        candidate = (m.group("text") if m else line).strip(" -\t")
        if len(candidate) < 8 or len(candidate) > 260:
            continue
        if not has_action_cue(candidate) and not m:
            continue
        norm = " ".join(candidate.lower().split())
        if norm in seen:
            continue
        seen.add(norm)
        due = date_facts(candidate)
        items.append({
            "text": candidate[:260],
            "due_hint": due[0] if due else "",
            "confidence": 0.82 if m else 0.68,
        })
        if len(items) >= limit:
            break
    if not items:
        for s in sentences(text, min_len=12, max_len=220):
            if has_action_cue(s):
                norm = " ".join(s.lower().split())
                if norm in seen:
                    continue
                seen.add(norm)
                due = date_facts(s)
                items.append({"text": s[:260], "due_hint": due[0] if due else "", "confidence": 0.6})
            if len(items) >= limit:
                break
    return items


async def sync_action_items_from_text(
    db: AsyncSession,
    user_id: uuid.UUID,
    text: str,
    *,
    source_type: str,
    conversation_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
) -> list[ActionItem]:
    created: list[ActionItem] = []
    existing = {
        " ".join(r[0].lower().split())
        for r in (await db.execute(
            select(ActionItem.text).where(
                ActionItem.user_id == user_id,
                ActionItem.status == "open",
            )
        )).all()
    }
    for item in extract_action_items(text, limit=settings.briefing_max_items):
        norm = " ".join(item["text"].lower().split())
        if norm in existing:
            continue
        row = ActionItem(
            user_id=user_id,
            text=item["text"],
            source_type=source_type[:20],
            conversation_id=conversation_id,
            message_id=message_id,
            document_id=document_id,
            status="open",
            due_hint=item["due_hint"][:100],
            confidence=float(item["confidence"]),
        )
        db.add(row)
        created.append(row)
        existing.add(norm)
    if created:
        await db.flush()
    return created


async def _fetch_news_for_topic(topic: str, news_api_key: str | None) -> list[dict]:
    """Fetch recent news articles for a given topic.

    Returns list of dicts with title, source, date, url. Empty list if no news or no key.
    """
    if not news_api_key:
        return []
    import httpx
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://newsapi.org/v2/everything",
                params={
                    "q": topic,
                    "language": "en",
                    "pageSize": 3,
                    "apiKey": news_api_key,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            articles = data.get("articles", [])
            results = []
            for a in articles:
                published = a.get("publishedAt", "")
                results.append({
                    "title": a.get("title", ""),
                    "source": a.get("source", {}).get("name", ""),
                    "date": published[:10] if published else "",
                    "url": a.get("url", ""),
                })
            return results
    except Exception:  # pragma: no cover
        return []


async def generate_briefing(
    db: AsyncSession, user_id: uuid.UUID, *, period: str = "daily"
) -> Briefing:
    now = datetime.now(UTC)
    days = 1 if period == "daily" else 7
    since = now - timedelta(days=days)

    recent_docs = list((await db.execute(
        select(Document).where(
            Document.user_id == user_id,
            Document.deleted_at.is_(None),
            Document.created_at >= since,
        ).order_by(Document.created_at.desc()).limit(settings.briefing_max_items)
    )).scalars().all())

    recent_messages = list((await db.execute(
        select(Message).where(
            Message.user_id == user_id,
            Message.role == "assistant",
            Message.created_at >= since,
        ).order_by(Message.created_at.desc()).limit(50)
    )).scalars().all())

    open_actions = list((await db.execute(
        select(ActionItem).where(
            ActionItem.user_id == user_id,
            ActionItem.status == "open",
        ).order_by(ActionItem.created_at.desc()).limit(settings.briefing_max_items)
    )).scalars().all())

    # pull action items from recent assistant messages too
    for msg in recent_messages[:10]:
        await sync_action_items_from_text(
            db, user_id, msg.content, source_type="conversation",
            conversation_id=msg.conversation_id, message_id=msg.id,
        )
    # refresh open actions after sync
    open_actions = list((await db.execute(
        select(ActionItem).where(ActionItem.user_id == user_id, ActionItem.status == "open")
        .order_by(ActionItem.created_at.desc()).limit(settings.briefing_max_items)
    )).scalars().all())

    mem_count = (await db.execute(
        select(func.count(Memory.id)).where(
            Memory.user_id == user_id, Memory.deleted_at.is_(None), Memory.status == "approved"
        )
    )).scalar_one()
    conv_count = (await db.execute(
        select(func.count(Conversation.id)).where(
            Conversation.user_id == user_id, Conversation.deleted_at.is_(None), Conversation.updated_at >= since
        )
    )).scalar_one()
    usage_count = (await db.execute(
        select(func.count(UsageLog.id)).where(UsageLog.user_id == user_id, UsageLog.created_at >= since)
    )).scalar_one()

    pending_items = [a for a in open_actions if a.due_hint]
    # Fetch news for each recently mentioned topic (from document filenames or action items)
    news_by_topic: dict[str, list[dict]] = {}
    if settings.news_api_key:
        for d in recent_docs[:5]:
            topic = d.filename.split(".", 1)[0][:60]
            news = await _fetch_news_for_topic(topic, settings.news_api_key)
            if news:
                news_by_topic[topic] = news
        # Also check action item texts for topics
        for a in open_actions[:5]:
            topic = a.text[:60]
            if topic not in news_by_topic:
                news = await _fetch_news_for_topic(topic, settings.news_api_key)
                if news:
                    news_by_topic[topic] = news

    sections = {
        "recent_documents": [{"id": str(d.id), "filename": d.filename, "status": d.status} for d in recent_docs[:10]],
        "open_actions": [{"id": str(a.id), "text": a.text, "due_hint": a.due_hint, "status": a.status} for a in open_actions[:15]],
        "pending_items": [{"id": str(a.id), "text": a.text, "due_hint": a.due_hint} for a in pending_items[:10]],
        "suggested_next_actions": [
            f"Review: {a.text}" for a in open_actions[:5]
        ] or ["Upload a document or ask a question to start building your workspace."],
        "news_by_topic": news_by_topic,
    }
    lines = [f"# {'Daily' if period == 'daily' else 'Weekly'} briefing", ""]
    lines.append("## Recent documents")
    lines.extend([f"- {d.filename} ({d.status})" for d in recent_docs[:10]] or ["- No new documents in this period."])
    lines.append("\n## Open action items")
    lines.extend([f"- {a.text}" + (f" (due: {a.due_hint})" if a.due_hint else "") for a in open_actions[:10]] or ["- No open action items detected."])
    lines.append("\n## Pending / dated items")
    lines.extend([f"- {a.text} ({a.due_hint})" for a in pending_items[:10]] or ["- No dated pending items."])
    lines.append("\n## Suggested next actions")
    lines.extend([f"- {s}" for s in sections["suggested_next_actions"][:5]])
    # News section
    lines.append("\n## Recent news")
    if sections.get("news_by_topic"):
        for topic, articles in sections["news_by_topic"].items():
            lines.append(f"### {topic}")
            for art in articles:
                date_str = art.get("date", "")
                lines.append(f"- [{art['title']}]({art['url']}) ({art['source']} {date_str or ''})")
    else:
        lines.append("- No news API key configured; enable NEWS_API_KEY in environment for topic-based news.")
    markdown = "\n".join(lines)

    briefing = Briefing(
        user_id=user_id,
        period=period,
        markdown=markdown,
        sections=sections,
        stats={
            "recent_documents": len(recent_docs),
            "open_actions": len(open_actions),
            "active_conversations": int(conv_count),
            "approved_memories": int(mem_count),
            "usage_events": int(usage_count),
        },
        range_start=since,
        range_end=now,
    )
    db.add(briefing)
    await db.commit()
    await db.refresh(briefing)
    return briefing
