from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient, Response

from app.auth import create_access_token, decode_access_token, decrypt_token, encrypt_token


def test_fernet_token_encryption_roundtrip():
    """Verify that GitHub tokens can be encrypted and cleanly decrypted."""
    raw_token = "gho_super_secret_github_token_999"
    encrypted = encrypt_token(raw_token)
    assert encrypted != raw_token
    assert "gho_" not in encrypted

    decrypted = decrypt_token(encrypted)
    assert decrypted == raw_token


def test_jwt_create_and_decode():
    """Verify JWT access token generation and claims parsing."""
    user_id = 42
    token = create_access_token(user_id)
    payload = decode_access_token(token)
    assert payload["sub"] == str(user_id)
    assert "exp" in payload


@pytest.mark.asyncio
async def test_github_login_redirect(client: AsyncClient, monkeypatch):
    """GET /auth/github/login preserves the frontend's OAuth state."""
    from app.config import settings

    monkeypatch.setattr(settings, "GITHUB_CLIENT_ID", "test-client")
    response = await client.get(
        "/auth/github/login?state=oauth-state-1234567890",
        follow_redirects=False,
    )
    assert response.status_code in (302, 307)
    location = response.headers["location"]
    assert "github.com/login/oauth/authorize" in location
    query = parse_qs(urlparse(location).query)
    assert set(query["scope"][0].split()) == {"read:user", "public_repo"}
    assert query["state"] == ["oauth-state-1234567890"]


@pytest.mark.asyncio
async def test_github_callback_success(client: AsyncClient, monkeypatch):
    """GET /auth/github/callback exchanges code, creates user, and returns JWT."""
    fake_code = "gh_code_abc123"
    from app.config import settings

    monkeypatch.setattr(settings, "GITHUB_CLIENT_ID", "test-client")
    monkeypatch.setattr(settings, "GITHUB_CLIENT_SECRET", "test-secret")

    mock_client = AsyncMock()
    mock_client.post.return_value = Response(
        200, json={"access_token": "gho_mock_access_token_123", "token_type": "bearer"}
    )
    mock_client.get.return_value = Response(
        200,
        json={
            "id": 88888,
            "login": "octocat",
            "avatar_url": "https://avatars.githubusercontent.com/u/88888",
        },
    )
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    with patch("app.auth.httpx.AsyncClient", return_value=mock_client):
        response = await client.get(f"/auth/github/callback?code={fake_code}")
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["github_id"] == 88888
        assert data["user"]["username"] == "octocat"


@pytest.mark.asyncio
async def test_github_login_requires_oauth_configuration(client: AsyncClient, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "GITHUB_CLIENT_ID", "")
    response = await client.get(
        "/auth/github/login?state=oauth-state-1234567890",
        follow_redirects=False,
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "GitHub OAuth is not configured"


@pytest.mark.asyncio
async def test_protected_route_without_token(client: AsyncClient):
    """Requests without Authorization header must return 401."""
    response = await client.get("/projects/1")
    assert response.status_code == 401
    assert "Not authenticated" in response.json()["detail"]


@pytest.mark.asyncio
async def test_protected_route_with_invalid_token(client: AsyncClient):
    """Requests with malformed token must return 401."""
    headers = {"Authorization": "Bearer invalid.jwt.token"}
    response = await client.get("/projects/1", headers=headers)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_github_oauth_preserves_safe_invite_redirect_and_role(client: AsyncClient):
    """Signed OAuth state round-trips safe /invite/{token} redirects and chosen role."""
    login_resp = await client.get(
        "/auth/github/login?role=student&redirect=%2Finvite%2Fabc-token-123",
        follow_redirects=False,
    )
    assert login_resp.status_code in (302, 307)
    location = login_resp.headers["location"]
    parsed = urlparse(location)
    query = parse_qs(parsed.query)
    assert "state" in query
    state = query["state"][0]

    mock_client = AsyncMock()
    mock_client.post.return_value = Response(
        200, json={"access_token": "gho_mock_access_token_456", "token_type": "bearer"}
    )
    mock_client.get.return_value = Response(
        200,
        json={"id": 99991, "login": "invited_dev", "avatar_url": "https://avatars.githubusercontent.com/u/99991"},
    )
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    with patch("app.auth.httpx.AsyncClient", return_value=mock_client):
        cb_resp = await client.get(f"/auth/github/callback?code=gh_code_xyz&state={state}")
        assert cb_resp.status_code == 200
        data = cb_resp.json()
        assert data["redirect_to"] == "/invite/abc-token-123"
        assert data["role"] == "student"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unsafe_redirect",
    [
        "https://evil.example/steal",
        "//evil.example/steal",
        "/\\evil.example",
        "javascript:alert(1)",
    ],
)
async def test_github_oauth_rejects_unsafe_redirects(client: AsyncClient, unsafe_redirect: str):
    """GET /auth/github/login must reject external or malformed redirect URLs."""
    resp = await client.get(
        "/auth/github/login",
        params={"role": "student", "redirect": unsafe_redirect},
        follow_redirects=False,
    )
    assert resp.status_code == 400
    assert "Invalid redirect URL" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_github_callback_rejects_tampered_state(client: AsyncClient):
    """GET /auth/github/callback must reject invalid or tampered OAuth state."""
    resp = await client.get("/auth/github/callback?code=gh_code_xyz&state=tampered.jwt.state")
    assert resp.status_code == 400
    assert "OAuth state" in resp.json()["detail"]
