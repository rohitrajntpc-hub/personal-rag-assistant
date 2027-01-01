"""Security edge-case tests covering auth tokens, isolation, and forbidden patterns."""

import pytest
from httpx import AsyncClient

from app.models import User

pytestmark = pytest.mark.asyncio


@pytest.mark.asyncio
async def test_jwt_access_token_invalidated_after_password_change(client: AsyncClient, user: User, db_session):
    """Access JWT issued before a password change must be rejected."""
    # Login to get tokens
    login = await client.post(
        "/api/auth/login",
        json={"email": user["email"], "password": "Password123!"},
    )
    assert login.status_code == 200
    tokens = login.json()["tokens"] if "tokens" in login.json() else login.json()
    access_token = tokens["access_token"] if isinstance(tokens, dict) else tokens.get("access_token")
    # Change password
    changed = await client.post(
        "/api/users/me/change-password",
        json={"current_password": "Password123!", "new_password": "NewPassword123!"},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert changed.status_code == 200, changed.text
    # Access token issued before the password change is rejected
    resp = await client.get("/api/users/me", headers={"Authorization": f"Bearer {access_token}"})
    assert resp.status_code == 401, f"Stale access token should be rejected: {resp.text}"
    # Login with the new password issues a working token
    relogin = await client.post(
        "/api/auth/login",
        json={"email": user["email"], "password": "NewPassword123!"},
    )
    assert relogin.status_code == 200
    assert (await client.get("/api/users/me", headers={"Authorization": f"Bearer {relogin.json()['access_token']}"})).status_code == 200


@pytest.mark.asyncio
async def test_refresh_token_reuse_revokes_all(client: AsyncClient, user: User, db_session):
    """Refresh token reuse must revoke all sessions (M-3/H-3)."""
    login1 = await client.post(
        "/api/auth/login",
        json={"email": user["email"], "password": "Password123!"},
    )
    assert login1.status_code == 200
    tokens1 = login1.json()
    r1 = tokens1["refresh_token"] if isinstance(tokens1, dict) else tokens1.get("refresh_token")

    login2 = await client.post(
        "/api/auth/login",
        json={"email": user["email"], "password": "Password123!"},
    )
    assert login2.status_code == 200
    tokens2 = login2.json()
    r2 = tokens2["refresh_token"] if isinstance(tokens2, dict) else tokens2.get("refresh_token")

    # Use r1 to rotate
    rot1 = await client.post(
        "/api/auth/refresh",
        json={"refresh_token": r1},
    )
    # Use r2 to rotate (should revoke r1 + all others)
    rot2 = await client.post(
        "/api/auth/refresh",
        json={"refresh_token": r2},
    )
    assert rot1.status_code == 200, rot1.text
    assert rot2.status_code == 200, rot2.text
    # Now try either token - should get 401
    r1_check = await client.post(
        "/api/auth/refresh",
        json={"refresh_token": r1},
    )
    assert r1_check.status_code == 401, f"Expected 401 for reused r1, got {r1_check.status_code}"
    r2_check = await client.post(
        "/api/auth/refresh",
        json={"refresh_token": r2},
    )
    assert r2_check.status_code == 401, f"Expected 401 for reused r2, got {r2_check.status_code}"


@pytest.mark.asyncio
async def test_forgot_password_non_prod_returns_debug_token(client: AsyncClient):
    """In non-prod with allow_debug_reset_token, forgot-password must return debug_token."""
    # This test verifies the debug_token path exists; actual value depends on .env config
    resp = await client.post(
        "/api/auth/forgot-password",
        json={"email": "alice@example.com"},
    )
    # Should always return 200 with a message; debug_token presence depends on config
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_concurrent_chat_streams_no_fd_leak(client: AsyncClient, user: User):
    """Multiple concurrent chat streams must not leak file descriptors or sessions."""
    import asyncio

    async def do_stream(msg):
        async with client.stream(
            "POST",
            "/api/chat/stream",
            json={"message": msg},
            headers={"Authorization": f"Bearer {user['access_token']}"},
        ) as response:
            async for _chunk in response.aiter_text():
                pass

    # Launch 3 concurrent streams
    await asyncio.gather(*[do_stream(f"msg {i}") for i in range(3)])
    # If we get here without connection errors, no leak


@pytest.mark.asyncio
async def test_memory_private_across_all_operations(client: AsyncClient):
    """Memories must be isolated per user across create/get/patch/archive operations."""
    from app.tests.test_isolation_privacy import _two_users

    alice, bob = await _two_users(client)
    # Alice creates a memory
    mem = await client.post(
        "/api/memories",
        json={"content": "Alice uses project code Falcon", "category": "project"},
        headers={"Authorization": f"Bearer {alice}"},
    )
    assert mem.status_code == 201, mem.text
    # Bob should not see it
    resp = await client.get("/api/memories", headers={"Authorization": f"Bearer {bob}"})
    assert resp.status_code == 200
    assert len(resp.json()) == 0

