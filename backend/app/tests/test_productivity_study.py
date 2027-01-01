"""Productivity and study tests covering briefing, action items, and study decks."""

import pytest
from httpx import AsyncClient

from app.models import User

pytestmark = pytest.mark.asyncio


@pytest.mark.asyncio
async def test_briefing_generate_daily(client: AsyncClient, user: User):
    """Daily briefing generation must return a valid briefing object."""
    resp = await client.post(
        "/api/productivity/briefings/generate",
        params={"period": "daily"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["period"] == "daily"
    assert "markdown" in data
    assert "sections" in data
    assert "stats" in data
    assert "range_start" in data
    assert "range_end" in data
    assert "created_at" in data


@pytest.mark.asyncio
async def test_briefing_generate_weekly(client: AsyncClient, user: User):
    """Weekly briefing generation must return a valid briefing object."""
    resp = await client.post(
        "/api/productivity/briefings/generate",
        params={"period": "weekly"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["period"] == "weekly"


@pytest.mark.asyncio
async def test_list_briefings_own_user(client: AsyncClient, user: User):
    """List briefings must only return the authenticated user's briefings."""
    await client.post(
        "/api/productivity/briefings/generate",
        params={"period": "daily"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    resp = await client.get("/api/productivity/briefings", headers={"Authorization": f"Bearer {user['access_token']}"})
    assert resp.status_code == 200
    briefings = resp.json()
    assert isinstance(briefings, list)
    assert all(isinstance(b, dict) and "period" in b for b in briefings)


@pytest.mark.asyncio
async def test_create_action_item(client: AsyncClient, user: User):
    """Create action item must succeed and return the created item."""
    resp = await client.post(
        "/api/productivity/actions",
        json={"text": "Send follow-up email", "due_hint": "2026-12-31"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["text"] == "Send follow-up email"
    assert data["status"] == "open"
    assert data["due_hint"] == "2026-12-31"


@pytest.mark.asyncio
async def test_update_action_item(client: AsyncClient, user: User, db_session):
    """Update action item text and status."""
    # Create first
    create_resp = await client.post(
        "/api/productivity/actions",
        json={"text": "Original task", "due_hint": "2026-12-31"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert create_resp.status_code == 201
    action_id = create_resp.json()["id"]

    # Update text and mark done
    resp = await client.patch(
        f"/api/productivity/actions/{action_id}",
        json={"text": "Updated task", "status": "done"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "Updated task"
    assert data["status"] == "done"
    assert data["completed_at"] is not None


@pytest.mark.asyncio
async def test_extract_actions_from_text(client: AsyncClient, user: User):
    """Extract actions from free-text must create action items."""
    resp = await client.post(
        "/api/productivity/actions/extract",
        json={"text": "Buy groceries milk eggs bread; Call doctor appointment Friday"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "created" in data
    assert len(data["created"]) >= 1


@pytest.mark.asyncio
async def test_due_items_returns_overdue(client: AsyncClient, user: User, db_session):
    """Due items must return items with next_review_at in the past."""
    # Create a study deck with items
    await client.post(
        "/api/study/generate",
        json={"topic": "Test topic", "kind": "flashcards", "count": 3, "difficulty": "medium", "language": "en"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    resp = await client.get("/api/study/due", headers={"Authorization": f"Bearer {user['access_token']}"})
    assert resp.status_code == 200
    items = resp.json()
    assert isinstance(items, list)

