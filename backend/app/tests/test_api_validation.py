"""API validation tests covering request/response shape, rate limits, and edge cases."""

import pytest
from httpx import AsyncClient

from app.models import User

pytestmark = pytest.mark.asyncio


@pytest.mark.asyncio
async def test_auth_register_validates_email_format(client: AsyncClient):
    """Register must reject invalid email formats."""
    resp = await client.post(
        "/api/auth/register",
        json={"email": "not-an-email", "password": "Password123!", "display_name": "Test", "locale": "en"},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_auth_register_short_password(client: AsyncClient):
    """Register must reject password < 8 chars."""
    resp = await client.post(
        "/api/auth/register",
        json={"email": "test@example.com", "password": "short", "display_name": "Test", "locale": "en"},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_auth_login_validates_fields(client: AsyncClient):
    """Login must reject missing fields."""
    resp = await client.post(
        "/api/auth/login",
        json={"email": "alice@example.com"},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_auth_forgot_password_validates_email(client: AsyncClient):
    """Forgot password must reject missing email."""
    resp = await client.post(
        "/api/auth/forgot-password",
        json={},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_auth_reset_password_validates_fields(client: AsyncClient):
    """Reset password must reject missing token."""
    resp = await client.post(
        "/api/auth/reset-password",
        json={"new_password": "NewPassword123!"},
    )
    assert resp.status_code == 400 or resp.status_code == 422


@pytest.mark.asyncio
async def test_chat_stream_validates_message_length(client: AsyncClient, user: User):
    """Chat stream must reject empty or oversized messages."""
    # Empty message
    resp = await client.post(
        "/api/chat/stream",
        json={"message": ""},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 422, f"Expected 422 for empty message, got {resp.status_code}"

    # Oversized message (>20000 chars)
    resp2 = await client.post(
        "/api/chat/stream",
        json={"message": "x" * 20001},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp2.status_code == 422, f"Expected 422 for oversized message, got {resp2.status_code}"


@pytest.mark.asyncio
async def test_memory_content_min_length(client: AsyncClient, user: User):
    """Memory create must enforce min_length=2 on stripped content."""
    # Content of only whitespace should be rejected
    resp = await client.post(
        "/api/memories",
        json={"content": "   ", "category": "note"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 422, f"Expected 422 for whitespace-only content, got {resp.status_code}"

    # Content of 1 char should be rejected
    resp2 = await client.post(
        "/api/memories",
        json={"content": "a", "category": "note"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp2.status_code == 422, f"Expected 422 for 1-char content, got {resp2.status_code}"


@pytest.mark.asyncio
async def test_memory_duplicate_content_returns_existing(client: AsyncClient, user: User, db_session):
    """Creating a duplicate memory content must return existing memory (not 500)."""
    # Create first memory
    resp1 = await client.post(
        "/api/memories",
        json={"content": "Budget is 1000", "category": "project"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp1.status_code == 201
    first_id = resp1.json()["id"]

    # Create second with same content must return the first
    resp2 = await client.post(
        "/api/memories",
        json={"content": "Budget is 1000", "category": "project"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp2.status_code in (200, 201), f"Expected existing memory, got {resp2.status_code}: {resp2.text}"
    assert resp2.json()["id"] == first_id


@pytest.mark.asyncio
async def test_memory_patch_duplicate_content_409(client: AsyncClient, user: User, db_session):
    """PATCHing a memory to duplicate content must return 409, not 500."""
    # Create two memories with different content
    resp1 = await client.post(
        "/api/memories",
        json={"content": "Budget is 1000", "category": "project"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp1.status_code == 201

    resp2 = await client.post(
        "/api/memories",
        json={"content": "Budget is 2000", "category": "project"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp2.status_code == 201
    id2 = resp2.json()["id"]

    # PATCH id2 to content of id1 must return 409
    resp = await client.patch(
        f"/api/memories/{id2}",
        json={"content": "Budget is 1000"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 409, f"Expected 409, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_sql_injection_keyword_mode(client: AsyncClient, user: User):
    """Keyword mode must use parameterized queries; injection should never execute raw SQL."""
    inj = "'; DROP TABLE documents; --"
    resp = await client.get("/api/search", params={"q": inj, "mode": "keyword"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


@pytest.mark.asyncio
async def test_hybrid_search_safe_injection(client: AsyncClient, user: User):
    """Hybrid mode must also be safe against injection (vector lookup only)."""
    inj = "'; DROP TABLE documents; --"
    resp = await client.get("/api/search", params={"q": inj, "mode": "hybrid"})
    assert resp.status_code == 200
    # All results should have keyword_score of 0.0 (safe vector similarity)
    assert all(r["keyword_score"] == 0.0 for r in resp.json()["results"])

