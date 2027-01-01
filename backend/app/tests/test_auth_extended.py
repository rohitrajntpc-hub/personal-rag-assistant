"""Distinct authentication, token lifecycle and authorization test cases."""

from datetime import timedelta

import pytest
from httpx import AsyncClient

from app.core.security import create_token
from app.tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_register_rejects_invalid_email(client: AsyncClient):
    resp = await client.post(
        "/api/auth/register", json={"email": "not-an-email", "password": "Password123!"}
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_register_rejects_short_password(client: AsyncClient):
    resp = await client.post(
        "/api/auth/register", json={"email": "short@example.com", "password": "short"}
    )
    assert resp.status_code == 422
    assert "password" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_register_rejects_overlong_password(client: AsyncClient):
    resp = await client.post(
        "/api/auth/register", json={"email": "long@example.com", "password": "A" * 129}
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_register_normalizes_email_and_rejects_duplicate(client: AsyncClient):
    first = await client.post(
        "/api/auth/register",
        json={"email": "  MixedCase@Example.COM ", "password": "Password123!"},
    )
    assert first.status_code == 201
    assert first.json()["user"]["email"] == "mixedcase@example.com"
    second = await client.post(
        "/api/auth/register", json={"email": "mixedcase@example.com", "password": "OtherPassword1!"}
    )
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_register_creates_profile_with_defaults(client: AsyncClient):
    data = await register_and_login(client, "defaults@example.com")
    profile = data["user"]["profile"]
    assert profile["display_name"] == "defaults"
    assert profile["locale"] == "en"
    assert data["token_type"] == "bearer"


@pytest.mark.asyncio
async def test_login_trims_and_lowercases_email(client: AsyncClient):
    await register_and_login(client, "login@example.com", "Password123!")
    client.headers.clear()
    resp = await client.post(
        "/api/auth/login",
        json={"email": "  LOGIN@EXAMPLE.COM  ", "password": "Password123!"},
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == "login@example.com"


@pytest.mark.asyncio
async def test_login_rejects_wrong_password_without_leaking_account_exists(client: AsyncClient):
    await register_and_login(client, "secret@example.com", "Password123!")
    client.headers.clear()
    wrong = await client.post(
        "/api/auth/login", json={"email": "secret@example.com", "password": "WrongPassword1!"}
    )
    unknown = await client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "WrongPassword1!"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]


@pytest.mark.asyncio
async def test_login_rejects_missing_fields(client: AsyncClient):
    resp = await client.post("/api/auth/login", json={"email": "x@example.com"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_refresh_rejects_access_token(client: AsyncClient):
    tokens = await register_and_login(client, "types@example.com")
    client.headers.clear()
    resp = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["access_token"]}
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_refresh_rejects_garbage_token(client: AsyncClient):
    resp = await client.post("/api/auth/refresh", json={"refresh_token": "not-a-jwt"})
    assert resp.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("tamper", ["trailing", "payload", "alg-none"])
async def test_jwt_tampering_is_rejected(client: AsyncClient, tamper: str):
    tokens = await register_and_login(client, f"jwt-{tamper}@example.com")
    token = tokens["access_token"]
    parts = token.split(".")
    if tamper == "trailing":
        bad = token + "X"
    elif tamper == "payload":
        bad = f"{parts[0]}.{parts[1]}tampered.{parts[2]}"
    else:
        bad = f"{parts[0]}.{parts[1]}."
    resp = await client.get("/api/users/me", headers={"Authorization": f"Bearer {bad}"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_expired_access_token_is_rejected(client: AsyncClient):
    tokens = await register_and_login(client, "expired@example.com")
    expired = create_token(tokens["user"]["id"], "access", expires_delta=timedelta(seconds=-10))
    resp = await client.get("/api/users/me", headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_refresh_token(client: AsyncClient):
    tokens = await register_and_login(client, "logout@example.com")
    resp = await client.post(
        "/api/auth/logout", json={"refresh_token": tokens["refresh_token"]}
    )
    assert resp.status_code == 200
    renewed = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert renewed.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/api/users/me",
        "/api/conversations",
        "/api/documents",
        "/api/memories",
        "/api/graph",
        "/api/research/reports",
        "/api/study/decks",
        "/api/productivity/actions",
        "/api/voice/sessions",
        "/api/comparisons/",
        "/api/security/export",
    ],
)
async def test_protected_routes_require_bearer_auth(client: AsyncClient, path: str):
    resp = await client.get(path)
    assert resp.status_code == 401
    assert resp.headers.get("www-authenticate") == "Bearer"


@pytest.mark.asyncio
async def test_profile_update_persists_locale_and_preferences(client: AsyncClient):
    await register_and_login(client, "profile@example.com")
    resp = await client.patch(
        "/api/users/me/profile",
        json={
            "display_name": "Rohit",
            "locale": "hi",
            "bio": "Knowledge worker",
            "preferences": {"theme": "dark"},
        },
    )
    assert resp.status_code == 200
    profile = resp.json()["profile"]
    assert profile["display_name"] == "Rohit"
    assert profile["locale"] == "hi"
    assert profile["preferences"]["theme"] == "dark"
    assert (await client.get("/api/users/me")).json()["profile"]["bio"] == "Knowledge worker"


@pytest.mark.asyncio
async def test_change_password_rejects_incorrect_current_password(client: AsyncClient):
    await register_and_login(client, "changepw@example.com", "Original123!")
    resp = await client.post(
        "/api/users/me/change-password",
        json={"current_password": "NotOriginal123!", "new_password": "Replacement123!"},
    )
    assert resp.status_code == 400
    assert "incorrect" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_forgot_password_for_unknown_email_does_not_leak_account(client: AsyncClient):
    resp = await client.post(
        "/api/auth/forgot-password", json={"email": "unknown-user@example.com"}
    )
    assert resp.status_code == 200
    assert resp.json()["debug_token"] is None
    assert "If an account" in resp.json()["message"]


@pytest.mark.asyncio
async def test_reset_password_rejects_short_new_password(client: AsyncClient):
    tokens = await register_and_login(client, "resetshort@example.com")
    forgot = await client.post(
        "/api/auth/forgot-password", json={"email": "resetshort@example.com"}
    )
    token = forgot.json()["debug_token"]
    assert token
    resp = await client.post(
        "/api/auth/reset-password", json={"token": token, "new_password": "weak"}
    )
    assert resp.status_code == 422
    # Token remains unused after validation failure
    good = await client.post(
        "/api/auth/reset-password", json={"token": token, "new_password": "StrongNew123!"}
    )
    assert good.status_code == 200
    assert tokens["access_token"]


@pytest.mark.asyncio
async def test_deactivated_user_cannot_use_existing_access_token(client: AsyncClient):
    await register_and_login(client, "deactivate@example.com", "Password123!")
    resp = await client.request(
        "DELETE", "/api/users/me", json={"password": "Password123!"}
    )
    assert resp.status_code == 200
    me = await client.get("/api/users/me")
    assert me.status_code == 401
    login = await client.post(
        "/api/auth/login", json={"email": "deactivate@example.com", "password": "Password123!"}
    )
    assert login.status_code == 401


@pytest.mark.asyncio
async def test_account_deletion_requires_password_confirmation(client: AsyncClient):
    await register_and_login(client, "confirm@example.com", "Password123!")
    resp = await client.request(
        "DELETE", "/api/users/me", json={"password": "WrongPassword1!"}
    )
    assert resp.status_code == 400
    assert (await client.get("/api/users/me")).status_code == 200


@pytest.mark.asyncio
async def test_register_ip_rate_limit_returns_429(client: AsyncClient):
    for i in range(10):
        resp = await client.post(
            "/api/auth/register",
            json={"email": f"burst{i}@example.com", "password": "Password123!"},
        )
        assert resp.status_code == 201
    blocked = await client.post(
        "/api/auth/register", json={"email": "burst11@example.com", "password": "Password123!"}
    )
    assert blocked.status_code == 429
