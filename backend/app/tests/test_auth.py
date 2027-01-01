import pytest
from httpx import AsyncClient

from app.tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_register_login_me_and_logout(client: AsyncClient):
    resp = await client.post(
        "/api/auth/register",
        json={"email": "User1@Example.com", "password": "SecretPass123", "display_name": "Rohit", "locale": "hi"},
    )
    assert resp.status_code == 201, resp.text
    tokens = resp.json()
    assert tokens["user"]["email"] == "user1@example.com"
    assert tokens["access_token"] and tokens["refresh_token"]

    # Duplicate email rejected
    dup = await client.post(
        "/api/auth/register",
        json={"email": "user1@example.com", "password": "SecretPass123"},
    )
    assert dup.status_code == 409

    # Weak password rejected
    weak = await client.post(
        "/api/auth/register",
        json={"email": "weak@example.com", "password": "short"},
    )
    assert weak.status_code == 422

    # Unauthenticated request blocked
    unauth = await client.get("/api/users/me")
    assert unauth.status_code == 401

    client.headers["Authorization"] = f"Bearer {tokens['access_token']}"
    me = await client.get("/api/users/me")
    assert me.status_code == 200
    assert me.json()["profile"]["locale"] == "hi"

    # Login with wrong password fails
    bad_login = await client.post("/api/auth/login", json={"email": "user1@example.com", "password": "WrongPass1"})
    assert bad_login.status_code == 401

    good_login = await client.post("/api/auth/login", json={"email": "user1@example.com", "password": "SecretPass123"})
    assert good_login.status_code == 200

    # Refresh rotation: old refresh token invalidated after use
    rt = tokens["refresh_token"]
    r1 = await client.post("/api/auth/refresh", json={"refresh_token": rt})
    assert r1.status_code == 200
    r2 = await client.post("/api/auth/refresh", json={"refresh_token": rt})
    assert r2.status_code == 401

    # Logout revokes current refresh token
    new_rt = r1.json()["refresh_token"]
    out = await client.post("/api/auth/logout", json={"refresh_token": new_rt})
    assert out.status_code == 200
    r3 = await client.post("/api/auth/refresh", json={"refresh_token": new_rt})
    assert r3.status_code == 401


@pytest.mark.asyncio
async def test_password_reset_flow(client: AsyncClient):
    registered = await client.post(
        "/api/auth/register", json={"email": "reset@example.com", "password": "OldPassword1"}
    )
    assert registered.status_code == 201
    old_access = registered.json()["access_token"]
    fp = await client.post("/api/auth/forgot-password", json={"email": "reset@example.com"})
    assert fp.status_code == 200
    token = fp.json().get("debug_token")
    assert token

    # Non-existent email does not leak account existence
    fp2 = await client.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    assert fp2.status_code == 200
    assert fp2.json().get("debug_token") is None

    rp = await client.post(
        "/api/auth/reset-password", json={"token": token, "new_password": "NewPassword9"}
    )
    assert rp.status_code == 200
    stale = await client.get("/api/users/me", headers={"Authorization": f"Bearer {old_access}"})
    assert stale.status_code == 401

    # Token cannot be reused
    rp2 = await client.post(
        "/api/auth/reset-password", json={"token": token, "new_password": "AnotherPass1"}
    )
    assert rp2.status_code == 400

    assert (await client.post("/api/auth/login", json={"email": "reset@example.com", "password": "OldPassword1"})).status_code == 401
    assert (await client.post("/api/auth/login", json={"email": "reset@example.com", "password": "NewPassword9"})).status_code == 200


@pytest.mark.asyncio
async def test_profile_change_password_and_account_deletion(client: AsyncClient):
    await register_and_login(client, "owner@example.com", "OwnerPass123")

    upd = await client.patch(
        "/api/users/me/profile",
        json={"display_name": "Updated Name", "locale": "hi", "preferences": {"theme": "dark"}},
    )
    assert upd.status_code == 200
    assert upd.json()["profile"]["display_name"] == "Updated Name"
    assert upd.json()["profile"]["preferences"]["theme"] == "dark"

    cp = await client.post(
        "/api/users/me/change-password",
        json={"current_password": "OwnerPass123", "new_password": "ChangedPass456"},
    )
    assert cp.status_code == 200
    # Old access token is invalidated; login with new password works
    fresh = await client.post("/api/auth/login", json={"email": "owner@example.com", "password": "ChangedPass456"})
    assert fresh.status_code == 200
    client.headers["Authorization"] = f"Bearer {fresh.json()['access_token']}"

    # Wrong password cannot delete account
    bad_del = await client.request("DELETE", "/api/users/me", json={"password": "Wrong"})
    assert bad_del.status_code == 400

    ok_del = await client.request("DELETE", "/api/users/me", json={"password": "ChangedPass456"})
    assert ok_del.status_code == 200
    me_after = await client.get("/api/users/me")
    assert me_after.status_code == 401
    assert (await client.post("/api/auth/login", json={"email": "owner@example.com", "password": "ChangedPass456"})).status_code == 401
