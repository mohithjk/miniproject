from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Edge, Node, ShareLink


@pytest.mark.asyncio
async def test_google_login_and_callback_creates_mentor_user(client: AsyncClient, monkeypatch):
    """Google OAuth login/callback creates a mentor user without requiring github_id."""
    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    unconfigured = await client.get("/auth/google/login", follow_redirects=False)
    assert unconfigured.status_code == 503

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "google-client-123")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "google-secret-456")

    login_res = await client.get("/auth/google/login?role=mentor", follow_redirects=False)
    assert login_res.status_code in (302, 307)
    location = login_res.headers["location"]
    assert "accounts.google.com/o/oauth2/v2/auth" in location
    state = parse_qs(urlparse(location).query)["state"][0]

    mock_client = AsyncMock()
    mock_client.post.return_value = Response(
        200, json={"access_token": "ya29.mock_google_token", "token_type": "Bearer"}
    )
    mock_client.get.return_value = Response(
        200,
        json={
            "sub": "google-sub-999",
            "email": "mentor@university.edu",
            "name": "Prof. Mentor",
            "picture": "https://example.com/mentor.png",
        },
    )
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    with patch("app.auth.httpx.AsyncClient", return_value=mock_client):
        cb_res = await client.get(f"/auth/google/callback?code=g_code_1&state={state}")
        assert cb_res.status_code == 200
        data = cb_res.json()
        assert data["role"] == "mentor"
        assert data["user"]["github_id"] is None
        assert data["user"]["google_id"] == "google-sub-999"
        assert data["user"]["email"] == "mentor@university.edu"
        assert data["user"]["auth_provider"] == "google"
        assert data["user"]["account_role"] == "mentor"


@pytest.mark.asyncio
async def test_mentor_dashboard_watch_view_only_and_hover_owners(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    """Mentors can watch shared projects, inspect node owners, and cannot invoke write endpoints."""
    student, _, student_headers = await create_user(github_id=701, username="student_lead")
    _, _, mentor_headers = await create_user(github_id=702, username="mentor_viewer")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Demo"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["README.md"]), \
         patch("app.services.github.fetch_repository_context", new_callable=AsyncMock, return_value={}), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        proj_res = await client.post(
            "/projects",
            json={"repo_owner": "team", "repo_name": "mentor-demo", "owner_role": "backend"},
            headers=student_headers,
        )
        assert proj_res.status_code == 201
        project_id = proj_res.json()["id"]

    n1 = Node(
        project_id=project_id,
        key="n1",
        title="Build API",
        description="Implement REST endpoints",
        role="backend",
        done_criteria="Endpoints return 200",
        path_hints=["backend/"],
        status="done",
        owner_id=student.id,
    )
    n2 = Node(
        project_id=project_id,
        key="n2",
        title="Build Dashboard",
        description="Create UI",
        role="frontend",
        done_criteria="UI renders",
        path_hints=["frontend/"],
        status="ready",
        owner_id=student.id,
    )
    test_db.add_all([n1, n2])
    await test_db.flush()
    test_db.add(Edge(project_id=project_id, from_node=n1.id, to_node=n2.id, state="dotted"))

    share_token = "mentor_share_tok_abc123"
    test_db.add(ShareLink(project_id=project_id, token=share_token, revoked=False))
    await test_db.commit()

    # Mentor watches project via full /view/{token} URL
    add_res = await client.post(
        "/mentor/projects",
        json={"token": f"http://localhost:3000/view/{share_token}"},
        headers=mentor_headers,
    )
    assert add_res.status_code == 201
    card = add_res.json()
    assert card["project_id"] == project_id
    assert card["progress"]["done"] == 1
    assert card["progress"]["total"] == 2
    assert card["active_tasks"][0]["owner_username"] == "student_lead"
    assert card["recent_completed"][0]["owner_username"] == "student_lead"

    # Mentor lists watched projects
    list_res = await client.get("/mentor/projects", headers=mentor_headers)
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1

    # Mentor fetches read-only tree with resolved owner_username for hover cards
    tree_res = await client.get(f"/mentor/projects/{project_id}/tree", headers=mentor_headers)
    assert tree_res.status_code == 200
    tree_data = tree_res.json()
    assert len(tree_data["members"]) == 1
    assert tree_data["members"][0]["username"] == "student_lead"
    assert all(node["owner_username"] == "student_lead" for node in tree_data["tree"]["nodes"])

    # Mentor is strictly blocked from mutating nodes or advancing tree
    confirm_res = await client.post(f"/nodes/{n2.id}/confirm", headers=mentor_headers)
    assert confirm_res.status_code == 403
    advance_res = await client.post(f"/projects/{project_id}/nodes/{n2.id}/advance", headers=mentor_headers)
    assert advance_res.status_code == 403

    # Mentor can remove project from their own watch list
    del_res = await client.delete(f"/mentor/projects/{project_id}", headers=mentor_headers)
    assert del_res.status_code == 200
    after_del = await client.get("/mentor/projects", headers=mentor_headers)
    assert after_del.json() == []
