from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, Job, Member


@pytest.mark.asyncio
async def test_create_project_success(client: AsyncClient, create_user, test_db: AsyncSession):
    """POST /projects should fetch repo info, register webhook, queue plan job, and add creator as member."""
    user, token, headers = await create_user(github_id=101, username="alice")

    payload = {
        "repo_owner": "alice-org",
        "repo_name": "demo-app",
        "owner_role": "backend",
    }

    mock_readme = "# Demo App\nWelcome to our microservices project."
    mock_tree = ["backend/main.py", "frontend/package.json", "docs/spec.md"]
    mock_hook = {"id": 12345, "active": True}

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=mock_readme), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=mock_tree), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value=mock_hook):

        response = await client.post("/projects", json=payload, headers=headers)
        assert response.status_code == 201
        data = response.json()

        assert data["repo_owner"] == "alice-org"
        assert data["repo_name"] == "demo-app"
        assert data["owner_id"] == user.id
        assert data["plan_status"] == "draft"
        assert data["status"] == "active"
        assert data["readme_text"] == mock_readme
        assert "webhook_secret" in data

        project_id = data["id"]

        # Verify creator was added as member
        mem_stmt = select(Member).where(Member.project_id == project_id, Member.user_id == user.id)
        mem_res = await test_db.execute(mem_stmt)
        member = mem_res.scalar_one_or_none()
        assert member is not None
        assert member.role == "backend"

        # Verify 'plan' job queued
        job_stmt = select(Job).where(Job.type == "plan")
        job_res = await test_db.execute(job_stmt)
        job = job_res.scalar_one_or_none()
        assert job is not None
        assert job.status == "pending"
        assert job.payload["project_id"] == project_id
        assert job.payload["file_tree"] == mock_tree

        # Verify project_created event logged
        event_stmt = select(Event).where(Event.project_id == project_id, Event.type == "project_created")
        event_res = await test_db.execute(event_stmt)
        event = event_res.scalar_one_or_none()
        assert event is not None


@pytest.mark.asyncio
async def test_create_project_duplicate_fails(client: AsyncClient, create_user):
    """Connecting the same repository twice should return 400 Bad Request."""
    user, _, headers = await create_user(github_id=102, username="bob")

    payload = {"repo_owner": "bob-org", "repo_name": "repeat-repo", "owner_role": "devops"}

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=""), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):

        # First connection succeeds
        res1 = await client.post("/projects", json=payload, headers=headers)
        assert res1.status_code == 201

        # Second connection fails
        res2 = await client.post("/projects", json=payload, headers=headers)
        assert res2.status_code == 400
        assert "already exists" in res2.json()["detail"]


@pytest.mark.asyncio
async def test_get_project_membership_authorization(client: AsyncClient, create_user):
    """Only project members can view project details via GET /projects/{id}."""
    owner, _, owner_headers = await create_user(github_id=201, username="project_owner")
    outsider, _, outsider_headers = await create_user(github_id=202, username="outsider")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=""), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):

        create_res = await client.post(
            "/projects",
            json={"repo_owner": "secure-org", "repo_name": "secrets", "owner_role": "security"},
            headers=owner_headers,
        )
        assert create_res.status_code == 201
        project_id = create_res.json()["id"]

    # 1. Project owner can access
    owner_view = await client.get(f"/projects/{project_id}", headers=owner_headers)
    assert owner_view.status_code == 200
    assert owner_view.json()["id"] == project_id

    # 2. Non-member receives 403 Forbidden
    outsider_view = await client.get(f"/projects/{project_id}", headers=outsider_headers)
    assert outsider_view.status_code == 403
    assert "not a member" in outsider_view.json()["detail"]

    # 3. Non-existent project returns 404
    missing_view = await client.get("/projects/99999", headers=owner_headers)
    assert missing_view.status_code == 404


@pytest.mark.asyncio
async def test_join_and_add_members(client: AsyncClient, create_user):
    """POST /projects/{id}/members rejects unauthorized self-joins and allows owner-authorized additions."""
    owner, _, owner_headers = await create_user(github_id=301, username="team_lead")
    dev_frontend, _, dev_headers = await create_user(github_id=302, username="frontend_dev")
    dev_ai, _, _ = await create_user(github_id=303, username="ai_engineer")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=""), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):

        create_res = await client.post(
            "/projects",
            json={"repo_owner": "team-org", "repo_name": "ai-app", "owner_role": "backend"},
            headers=owner_headers,
        )
        project_id = create_res.json()["id"]

    # 1. Arbitrary authenticated user cannot self-join without an invitation or owner action
    unauth_join = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "frontend"},
        headers=dev_headers,
    )
    assert unauth_join.status_code == 403

    # 2. Project owner adds frontend dev
    join_res = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "frontend", "user_id": dev_frontend.id},
        headers=owner_headers,
    )
    assert join_res.status_code == 201
    join_data = join_res.json()
    assert join_data["user_id"] == dev_frontend.id
    assert join_data["role"] == "frontend"

    # Frontend dev can now view the project
    dev_view = await client.get(f"/projects/{project_id}", headers=dev_headers)
    assert dev_view.status_code == 200

    # 3. Non-owner member cannot add other users directly
    non_owner_add = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "ai_ml", "user_id": dev_ai.id},
        headers=dev_headers,
    )
    assert non_owner_add.status_code == 403

    # 4. Duplicate member add by owner fails
    dup_join = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "frontend", "user_id": dev_frontend.id},
        headers=owner_headers,
    )
    assert dup_join.status_code == 400
    assert "already a member" in dup_join.json()["detail"]

    # 5. Project owner adds AI engineer
    add_ai_res = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "ai_ml", "user_id": dev_ai.id},
        headers=owner_headers,
    )
    assert add_ai_res.status_code == 201
    assert add_ai_res.json()["user_id"] == dev_ai.id
    assert add_ai_res.json()["role"] == "ai_ml"


@pytest.mark.asyncio
async def test_webhook_secret_restricted_to_owner(client: AsyncClient, create_user):
    """webhook_secret is returned to the project owner but omitted from ordinary member responses."""
    _, _, owner_headers = await create_user(github_id=311, username="secret_owner")
    member, _, member_headers = await create_user(github_id=312, username="ordinary_member")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Readme"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        create_res = await client.post(
            "/projects",
            json={"repo_owner": "sec-org", "repo_name": "sec-repo", "owner_role": "backend"},
            headers=owner_headers,
        )
        assert create_res.status_code == 201
        project_id = create_res.json()["id"]
        assert "webhook_secret" in create_res.json()

    # Add ordinary member via owner
    add_res = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "frontend", "user_id": member.id},
        headers=owner_headers,
    )
    assert add_res.status_code == 201

    # Owner sees webhook_secret on GET /projects/{id} and GET /projects
    owner_get = await client.get(f"/projects/{project_id}", headers=owner_headers)
    assert owner_get.status_code == 200
    assert "webhook_secret" in owner_get.json()

    owner_list = await client.get("/projects", headers=owner_headers)
    assert owner_list.status_code == 200
    assert "webhook_secret" in owner_list.json()[0]

    # Ordinary member never sees webhook_secret on GET /projects/{id} or GET /projects
    member_get = await client.get(f"/projects/{project_id}", headers=member_headers)
    assert member_get.status_code == 200
    assert "webhook_secret" not in member_get.text

    member_list = await client.get("/projects", headers=member_headers)
    assert member_list.status_code == 200
    assert len(member_list.json()) == 1
    assert "webhook_secret" not in member_list.text


@pytest.mark.asyncio
async def test_list_my_projects(client: AsyncClient, create_user):
    """GET /projects returns all projects where current user is owner or member."""
    user_a, _, headers_a = await create_user(github_id=1101, username="alice_list")
    user_b, _, headers_b = await create_user(github_id=1102, username="bob_list")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Readme"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):

        # Alice creates project 1 & 2
        p1 = await client.post("/projects", json={"repo_owner": "a", "repo_name": "p1"}, headers=headers_a)
        p1_id = p1.json()["id"]
        p2 = await client.post("/projects", json={"repo_owner": "a", "repo_name": "p2"}, headers=headers_a)
        p2_id = p2.json()["id"]

        # Bob creates project 3
        p3 = await client.post("/projects", json={"repo_owner": "b", "repo_name": "p3"}, headers=headers_b)
        p3_id = p3.json()["id"]

    # Alice (owner) adds Bob to project 1
    join_res = await client.post(
        f"/projects/{p1_id}/members",
        json={"role": "frontend", "user_id": user_b.id},
        headers=headers_a,
    )
    assert join_res.status_code == 201

    # Alice lists: should see p1 and p2, but not p3
    alice_list = await client.get("/projects", headers=headers_a)
    assert alice_list.status_code == 200
    alice_pids = {p["id"] for p in alice_list.json()}
    assert p1_id in alice_pids
    assert p2_id in alice_pids
    assert p3_id not in alice_pids

    # Bob lists: should see p1 (as member) and p3 (as owner), but not p2
    bob_list = await client.get("/projects", headers=headers_b)
    assert bob_list.status_code == 200
    bob_pids = {p["id"] for p in bob_list.json()}
    assert p1_id in bob_pids
    assert p3_id in bob_pids
    assert p2_id not in bob_pids


@pytest.mark.asyncio
async def test_create_project_tolerates_local_webhook_failure_in_dev(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
    monkeypatch,
):
    """In development with a localhost WEBHOOK_BASE_URL, webhook 404/400 should not block creation."""
    from app.config import settings

    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "WEBHOOK_BASE_URL", "http://localhost:8000")

    _, _, headers = await create_user(github_id=1201, username="local_dev")
    hook_error = HTTPException(status_code=400, detail="Failed to register GitHub webhook: 404 Not Found")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Local"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["README.md"]), \
         patch("app.services.github.fetch_repository_context", new_callable=AsyncMock, return_value={}), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, side_effect=hook_error):
        response = await client.post(
            "/projects",
            json={"repo_owner": "local-org", "repo_name": "demo-local", "owner_role": "frontend"},
            headers=headers,
        )
        assert response.status_code == 201
        project_id = response.json()["id"]

        event_stmt = select(Event).where(Event.project_id == project_id, Event.type == "project_created")
        event = (await test_db.execute(event_stmt)).scalar_one()
        assert event.payload["webhook_registered"] is False

        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        prod_res = await client.post(
            "/projects",
            json={"repo_owner": "local-org", "repo_name": "demo-prod", "owner_role": "frontend"},
            headers=headers,
        )
        assert prod_res.status_code == 400


@pytest.mark.asyncio
async def test_incremental_understanding_and_tree_growth_flow(client: AsyncClient, create_user):
    """Project starts with AI understanding, seeds 1 ready node on confirm, then grows step-by-step."""
    _, _, headers = await create_user(github_id=1301, username="incremental_owner")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Car AI"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["README.md", "data/cars.csv"]), \
         patch("app.services.github.fetch_repository_context", new_callable=AsyncMock, return_value={}), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        create_res = await client.post(
            "/projects",
            json={"repo_owner": "inc-org", "repo_name": "car-app", "owner_role": "backend"},
            headers=headers,
        )
        assert create_res.status_code == 201
        project = create_res.json()
        project_id = project["id"]
        assert project["understanding_confirmed"] is False
        assert project["project_understanding"]["suggested_roles"]

    # Tree has 0 nodes before understanding is confirmed
    pre_tree = await client.get(f"/projects/{project_id}/tree", headers=headers)
    assert pre_tree.status_code == 200
    assert pre_tree.json()["nodes"] == []

    # Refine understanding with user feedback
    refine_res = await client.post(
        f"/projects/{project_id}/understanding/refine",
        json={"user_feedback": "Prioritize dataset cleaning first."},
        headers=headers,
    )
    assert refine_res.status_code == 200
    assert "Prioritize dataset cleaning first." in refine_res.json()["summary"]

    # Confirm understanding -> creates ONLY 1 ready node
    confirm_res = await client.post(
        f"/projects/{project_id}/confirm-understanding",
        json={"roles": ["backend", "frontend"]},
        headers=headers,
    )
    assert confirm_res.status_code == 200
    confirm_data = confirm_res.json()
    assert len(confirm_data["tree"]["nodes"]) == 1
    first_node = confirm_data["initial_node"]
    assert first_node["status"] == "ready"
    assert first_node["parent_node_id"] is None

    # Advance first node -> marks n1 done, creates n2 (ready) connected by dotted edge
    adv1 = await client.post(f"/projects/{project_id}/nodes/{first_node['id']}/advance", headers=headers)
    assert adv1.status_code == 200
    adv1_data = adv1.json()
    assert adv1_data["completed_node"]["status"] == "done"
    assert len(adv1_data["new_nodes"]) == 1
    second_node = adv1_data["new_nodes"][0]
    assert second_node["status"] == "ready"
    assert second_node["parent_node_id"] == first_node["id"]
    assert len(adv1_data["new_edges"]) == 1
    assert adv1_data["new_edges"][0]["state"] == "dotted"

    # Advance second node -> incoming edge becomes solid
    adv2 = await client.post(f"/projects/{project_id}/nodes/{second_node['id']}/advance", headers=headers)
    assert adv2.status_code == 200
    edges = adv2.json()["tree"]["edges"]
    first_edge = next(e for e in edges if e["to_node"] == second_node["id"])
    assert first_edge["state"] == "solid"


@pytest.mark.asyncio
async def test_circular_pivot_detection_and_confirmation_flow(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    """README push/check detects pivot, dismiss clears it, confirm creates circular pivot + ready node."""
    import hashlib
    import hmac
    import json as json_module

    from app.services.jobs import run_worker_until_empty

    _, _, headers = await create_user(github_id=1401, username="pivot_owner")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# REST API"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["README.md"]), \
         patch("app.services.github.fetch_repository_context", new_callable=AsyncMock, return_value={}), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        create_res = await client.post(
            "/projects",
            json={"repo_owner": "pivot-org", "repo_name": "pivot-app", "owner_role": "backend"},
            headers=headers,
        )
        assert create_res.status_code == 201
        project_id = create_res.json()["id"]
        webhook_secret = create_res.json()["webhook_secret"]

    confirm_res = await client.post(
        f"/projects/{project_id}/confirm-understanding",
        json={"roles": ["backend", "frontend"]},
        headers=headers,
    )
    first_node = confirm_res.json()["initial_node"]
    adv1 = await client.post(f"/projects/{project_id}/nodes/{first_node['id']}/advance", headers=headers)
    second_node = adv1.json()["new_nodes"][0]

    # Simulate GitHub push webhook modifying README.md with shifted direction
    push_payload = {
        "ref": "refs/heads/main",
        "repository": {
            "name": "pivot-app",
            "full_name": "pivot-org/pivot-app",
            "owner": {"login": "pivot-org"},
        },
        "commits": [
            {
                "id": "abc1234567890abcdef1234567890abcdef12345",
                "message": "Update README with pivot to WebSockets",
                "timestamp": "2026-12-08T12:00:00Z",
                "author": {"username": "pivot_owner"},
                "added": [],
                "modified": ["README.md"],
                "removed": [],
            }
        ],
    }
    raw_body = json_module.dumps(push_payload).encode()
    sig = "sha256=" + hmac.new(webhook_secret.encode(), raw_body, hashlib.sha256).hexdigest()

    wh_res = await client.post(
        "/webhooks/github",
        content=raw_body,
        headers={
            "X-GitHub-Event": "push",
            "X-GitHub-Delivery": "delivery-pivot-1",
            "X-Hub-Signature-256": sig,
            "Content-Type": "application/json",
        },
    )
    assert wh_res.status_code == 200

    with patch(
        "app.services.github.fetch_readme",
        new_callable=AsyncMock,
        return_value="# Pivot to WebSocket Chat Platform",
    ):
        await run_worker_until_empty(test_db)

    proj_after_wh = (await client.get(f"/projects/{project_id}", headers=headers)).json()
    assert proj_after_wh["pending_pivot_prompt"] is not None
    assert "shift" in proj_after_wh["pending_pivot_prompt"]["detected_summary"].lower()

    # Dismissing clears pending_pivot_prompt without creating a pivot node
    dismiss_res = await client.post(
        f"/projects/{project_id}/confirm-pivot",
        json={"confirmed": False},
        headers=headers,
    )
    assert dismiss_res.status_code == 200
    assert dismiss_res.json()["status"] == "dismissed"
    proj_after_dismiss = (await client.get(f"/projects/{project_id}", headers=headers)).json()
    assert proj_after_dismiss["pending_pivot_prompt"] is None

    # Confirming pivot archives n2, creates circular pivot node from n1, and creates new ready task
    pivot_res = await client.post(
        f"/projects/{project_id}/confirm-pivot",
        json={"confirmed": True, "change_summary": "Switch to real-time WebSocket chat"},
        headers=headers,
    )
    assert pivot_res.status_code == 200
    pivot_data = pivot_res.json()
    assert pivot_data["status"] == "pivoted"
    assert pivot_data["pivot_node"]["node_type"] == "pivot"
    assert pivot_data["pivot_node"]["status"] == "done"
    assert pivot_data["pivot_node"]["parent_node_id"] == first_node["id"]
    assert pivot_data["initial_task_node"]["node_type"] == "task"
    assert pivot_data["initial_task_node"]["status"] == "ready"
    assert pivot_data["initial_task_node"]["parent_node_id"] == pivot_data["pivot_node"]["id"]

    nodes_by_id = {n["id"]: n for n in pivot_data["tree"]["nodes"]}
    assert nodes_by_id[first_node["id"]]["status"] == "done"
    assert nodes_by_id[second_node["id"]]["status"] == "archived"

    edges = pivot_data["tree"]["edges"]
    to_pivot = next(e for e in edges if e["to_node"] == pivot_data["pivot_node"]["id"])
    from_pivot = next(e for e in edges if e["from_node"] == pivot_data["pivot_node"]["id"])
    assert to_pivot["from_node"] == first_node["id"]
    assert to_pivot["state"] == "solid"
    assert from_pivot["to_node"] == pivot_data["initial_task_node"]["id"]
    assert from_pivot["state"] == "dotted"

    evt_stmt = select(Event).where(Event.project_id == project_id, Event.type == "project_pivoted")
    assert (await test_db.execute(evt_stmt)).scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_list_github_repos_flags_connected_projects(client: AsyncClient, create_user):
    """GET /projects/github/repos returns GitHub repos with connected_project_id populated."""
    _, _, headers = await create_user(github_id=1201, username="octo_dev")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Existing"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["README.md"]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        created = await client.post(
            "/projects",
            json={"repo_owner": "octo_dev", "repo_name": "already-connected", "owner_role": "frontend"},
            headers=headers,
        )
        assert created.status_code == 201
        connected_id = created.json()["id"]

    mock_repos = [
        {
            "id": 1001,
            "name": "already-connected",
            "full_name": "octo_dev/already-connected",
            "owner": "octo_dev",
            "description": "Connected repo",
            "private": False,
            "default_branch": "main",
            "html_url": "https://github.com/octo_dev/already-connected",
            "language": "TypeScript",
            "updated_at": "2026-12-08T10:00:00Z",
        },
        {
            "id": 1002,
            "name": "fresh-repo",
            "full_name": "octo_dev/fresh-repo",
            "owner": "octo_dev",
            "description": "Not yet connected",
            "private": False,
            "default_branch": "main",
            "html_url": "https://github.com/octo_dev/fresh-repo",
            "language": "Python",
            "updated_at": "2026-12-08T09:00:00Z",
        },
    ]

    with patch("app.services.github.list_user_repos", new_callable=AsyncMock, return_value=mock_repos):
        resp = await client.get("/projects/github/repos", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert data[0]["name"] == "already-connected"
        assert data[0]["connected_project_id"] == connected_id
        assert data[1]["name"] == "fresh-repo"
        assert data[1]["connected_project_id"] is None


@pytest.mark.asyncio
async def test_create_github_repo_and_readme_for_plan(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    """POST /projects/github/repos creates a GitHub repo, commits README.md, analyzes understanding, and creates a project."""
    user, _, headers = await create_user(github_id=1202, username="builder_dev")

    readme_md = (
        "# Canopy Planner\n\n"
        "## Overview\n"
        "A team project tracker with FastAPI backend and Next.js frontend.\n\n"
        "## Features\n"
        "- GitHub OAuth login\n"
        "- Interactive task DAG\n"
    )
    created_repo = {
        "id": 2001,
        "name": "canopy-planner",
        "full_name": "builder_dev/canopy-planner",
        "owner": "builder_dev",
        "description": "Team project tracker",
        "private": False,
        "default_branch": "main",
        "html_url": "https://github.com/builder_dev/canopy-planner",
    }

    with patch("app.services.github.create_repository", new_callable=AsyncMock, return_value=created_repo) as mock_create_repo, \
         patch("app.services.github.create_or_update_readme", new_callable=AsyncMock, return_value={"commit": {"sha": "abc"}}) as mock_readme, \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 99}):
        resp = await client.post(
            "/projects/github/repos",
            json={
                "repo_name": "canopy-planner",
                "description": "Team project tracker",
                "private": False,
                "owner_role": "frontend",
                "readme_content": readme_md,
            },
            headers=headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["repo_owner"] == "builder_dev"
        assert data["repo_name"] == "canopy-planner"
        assert data["readme_text"] == readme_md.strip()
        assert data["owner_id"] == user.id
        assert data["plan_status"] == "draft"
        assert data["understanding_confirmed"] is False
        assert data["project_understanding"] is not None

        mock_create_repo.assert_awaited_once()
        mock_readme.assert_awaited_once()

        project_id = data["id"]
        job = (await test_db.execute(select(Job).where(Job.type == "plan"))).scalar_one_or_none()
        assert job is not None
        assert job.payload["project_id"] == project_id
        assert "Canopy Planner" in job.payload["readme"]

        bad_resp = await client.post(
            "/projects/github/repos",
            json={
                "repo_name": "bad repo name!",
                "owner_role": "frontend",
                "readme_content": "# Valid readme",
            },
            headers=headers,
        )
        assert bad_resp.status_code == 422


@pytest.mark.asyncio
async def test_push_verify_test_code_then_confirm_advances_role_tasks(
    client: AsyncClient,
    create_user,
):
    """Different teammates get role-matched tasks; verify-push tests pushed code; confirm advances flowchart."""
    owner, _, owner_headers = await create_user(github_id=1301, username="backend_lead")
    fe_dev, _, fe_headers = await create_user(github_id=1302, username="frontend_dev")

    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Team App\nFastAPI + Next.js"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["README.md"]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        created = await client.post(
            "/projects",
            json={"repo_owner": "backend_lead", "repo_name": "team-flow", "owner_role": "backend"},
            headers=owner_headers,
        )
        assert created.status_code == 201
        project_id = created.json()["id"]

    # Add frontend teammate
    add_mem = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "frontend", "user_id": fe_dev.id},
        headers=owner_headers,
    )
    assert add_mem.status_code == 201

    # Confirm understanding -> generates initial backend node assigned to backend_lead
    confirm_res = await client.post(
        f"/projects/{project_id}/confirm-understanding",
        json={"roles": ["backend", "frontend"]},
        headers=owner_headers,
    )
    assert confirm_res.status_code == 200
    first_node = confirm_res.json()["initial_node"]
    assert first_node["status"] == "ready"
    assert first_node["owner_id"] == owner.id

    # Developer pushes code and tests it via /verify-push
    recent_commits = [
        {
            "sha": "abc1234567890",
            "message": f"feat({first_node['key']}): implement initial setup",
            "author_login": "backend_lead",
            "committed_at": "2026-12-09T00:00:00Z",
        }
    ]
    commit_detail = {
        "sha": "abc1234567890",
        "files": [
            {
                "filename": "backend/app/main.py",
                "status": "added",
                "additions": 42,
                "deletions": 0,
                "patch": "@@ -0,0 +1,5 @@\n+from fastapi import FastAPI\n+app = FastAPI()",
            }
        ],
    }
    ci_run = {"name": "CI", "status": "completed", "conclusion": "success", "head_sha": "abc1234567890"}

    with patch("app.services.github.list_recent_commits", new_callable=AsyncMock, return_value=recent_commits), \
         patch("app.services.github.fetch_commit", new_callable=AsyncMock, return_value=commit_detail), \
         patch("app.services.github.fetch_latest_workflow_status", new_callable=AsyncMock, return_value=ci_run):
        verify_res = await client.post(
            f"/projects/{project_id}/nodes/{first_node['id']}/verify-push",
            headers=owner_headers,
        )
        assert verify_res.status_code == 200
        vdata = verify_res.json()
        assert vdata["passed"] is True
        assert vdata["verdict"] == "done"
        assert vdata["ready_to_confirm"] is True
        assert vdata["node_status"] == "in_progress"
        assert len(vdata["checks"]) >= 2
        assert len(vdata["commits_checked"]) == 1

    # Node detail persists the structured test report & matched commit
    detail_res = await client.get(f"/nodes/{first_node['id']}", headers=fe_headers)
    assert detail_res.status_code == 200
    ddata = detail_res.json()
    assert len(ddata["commits"]) == 1
    assert ddata["latest_ai_decision"]["passed"] is True
    assert len(ddata["latest_ai_decision"]["checks"]) >= 2

    # Confirming advances flowchart and assigns next frontend task to frontend_dev
    adv_res = await client.post(
        f"/projects/{project_id}/nodes/{first_node['id']}/advance",
        headers=owner_headers,
    )
    assert adv_res.status_code == 200
    adv_data = adv_res.json()
    assert adv_data["completed_node"]["status"] == "done"
    assert len(adv_data["new_nodes"]) >= 1
    next_node = adv_data["new_nodes"][0]
    assert next_node["role"] == "frontend"
    assert next_node["owner_id"] == fe_dev.id
