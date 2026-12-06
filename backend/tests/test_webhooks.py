import hashlib
import hmac
import json
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Commit, Event, Job, Node, NodeCommit
from app.routers.webhooks import process_webhook_event
from app.services.jobs import process_match_job


def sign_body(secret: str, body_bytes: bytes) -> str:
    """Helper to compute GitHub X-Hub-Signature-256 header."""
    return "sha256=" + hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()


async def _setup_project(client: AsyncClient, create_user) -> tuple[int, str, str, str, dict[str, str]]:
    """Helper to create project and return (project_id, repo_owner, repo_name, webhook_secret, auth_headers)."""
    user, _, headers = await create_user(github_id=601, username="webhook_owner")
    repo_owner = "org-hooks"
    repo_name = f"repo-{user.id}"
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Readme"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["main.py"]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        resp = await client.post(
            "/projects",
            json={"repo_owner": repo_owner, "repo_name": repo_name},
            headers=headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        return data["id"], repo_owner, repo_name, data["webhook_secret"], headers


@pytest.mark.asyncio
async def test_webhook_missing_signature(client: AsyncClient, create_user):
    """Missing X-Hub-Signature-256 must return 401 Unauthorized."""
    project_id, repo_owner, repo_name, secret, _ = await _setup_project(client, create_user)

    body = {
        "repository": {"name": repo_name, "owner": {"login": repo_owner}},
        "commits": [],
    }
    raw_body = json.dumps(body).encode("utf-8")

    resp = await client.post(
        "/webhooks/github",
        content=raw_body,
        headers={"Content-Type": "application/json", "X-GitHub-Event": "push"},
    )
    assert resp.status_code == 401
    assert "Missing X-Hub-Signature-256" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_webhook_invalid_signature(client: AsyncClient, create_user):
    """Invalid signature hash must return 401 Unauthorized."""
    project_id, repo_owner, repo_name, secret, _ = await _setup_project(client, create_user)

    body = {
        "repository": {"name": repo_name, "owner": {"login": repo_owner}},
        "commits": [],
    }
    raw_body = json.dumps(body).encode("utf-8")

    resp = await client.post(
        "/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=invalid_hash_value_12345",
            "X-GitHub-Event": "push",
        },
    )
    assert resp.status_code == 401
    assert "Invalid webhook signature" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_webhook_valid_signature_ping(client: AsyncClient, create_user, test_db: AsyncSession):
    """Valid signature ping event returns pong and stores ping audit event."""
    user, _, headers = await create_user(github_id=602, username="ping_owner")
    repo_owner = "ping-org"
    repo_name = f"ping-repo-{user.id}"
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Readme"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["main.py"]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        proj_resp = await client.post(
            "/projects",
            json={"repo_owner": repo_owner, "repo_name": repo_name},
            headers=headers,
        )
        project_id = proj_resp.json()["id"]
        secret = proj_resp.json()["webhook_secret"]

    body = {
        "zen": "Responsive is better than fast.",
        "hook_id": 9999,
        "repository": {"name": repo_name, "owner": {"login": repo_owner}},
    }
    raw_body = json.dumps(body).encode("utf-8")
    sig = sign_body(secret, raw_body)

    resp = await client.post(
        "/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sig,
            "X-GitHub-Event": "ping",
            "X-GitHub-Delivery": "delivery-ping-1",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["message"] == "pong"

    # Verify event stored
    evt_stmt = select(Event).where(Event.project_id == project_id, Event.type == "ping")
    evt = (await test_db.execute(evt_stmt)).scalar_one_or_none()
    assert evt is not None
    assert evt.payload["hook_id"] == 9999


@pytest.mark.asyncio
async def test_webhook_duplicate_delivery_deduplication(
    client: AsyncClient, create_user, test_db: AsyncSession
):
    """Duplicate X-GitHub-Delivery requests are ignored on subsequent attempts."""
    user, _, headers = await create_user(github_id=603, username="dedupe_owner")
    repo_owner = "dedupe-org"
    repo_name = f"dedupe-repo-{user.id}"
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=""), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        proj_resp = await client.post(
            "/projects",
            json={"repo_owner": repo_owner, "repo_name": repo_name},
            headers=headers,
        )
        secret = proj_resp.json()["webhook_secret"]

    body = {
        "repository": {"name": repo_name, "owner": {"login": repo_owner}},
        "commits": [],
    }
    raw_body = json.dumps(body).encode("utf-8")
    sig = sign_body(secret, raw_body)
    delivery_id = "delivery-uuid-duplicate-test-123"

    # First delivery
    resp1 = await client.post(
        "/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sig,
            "X-GitHub-Delivery": delivery_id,
            "X-GitHub-Event": "push",
        },
    )
    assert resp1.status_code == 200
    assert resp1.json()["status"] == "accepted"

    # Second delivery with same delivery ID
    resp2 = await client.post(
        "/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sig,
            "X-GitHub-Delivery": delivery_id,
            "X-GitHub-Event": "push",
        },
    )
    assert resp2.status_code == 200
    assert resp2.json()["status"] == "ignored"
    assert resp2.json()["reason"] == "duplicate_delivery"


@pytest.mark.asyncio
async def test_process_push_webhook_stores_commits(
    client: AsyncClient, create_user, test_db: AsyncSession
):
    """Push event stores commits in database, logs push event, and queues match job."""
    user, _, headers = await create_user(github_id=604, username="commit_owner")
    repo_owner = "commit-org"
    repo_name = f"commit-repo-{user.id}"
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=""), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        proj_resp = await client.post(
            "/projects",
            json={"repo_owner": repo_owner, "repo_name": repo_name},
            headers=headers,
        )
        project_id = proj_resp.json()["id"]

    push_payload = {
        "ref": "refs/heads/main",
        "pusher": {"name": "commit_owner"},
        "commits": [
            {
                "id": "abc111222333444555666777888999000aaabbb",
                "message": "feat: add user authentication",
                "timestamp": "2026-11-10T12:00:00Z",
                "author": {"username": "commit_owner"},
                "added": ["app/auth.py"],
                "modified": ["app/main.py"],
                "removed": [],
            }
        ],
    }

    # Execute processor with test_db
    await process_webhook_event(project_id, "push", push_payload, db=test_db)

    # 1. Verify commit record
    c_stmt = select(Commit).where(Commit.project_id == project_id)
    commit = (await test_db.execute(c_stmt)).scalar_one_or_none()
    assert commit is not None
    assert commit.sha == "abc111222333444555666777888999000aaabbb"
    assert commit.author_login == "commit_owner"
    assert "app/auth.py" in commit.files
    assert "app/main.py" in commit.files

    # 2. Verify push event
    evt_stmt = select(Event).where(Event.project_id == project_id, Event.type == "push")
    evt = (await test_db.execute(evt_stmt)).scalar_one_or_none()
    assert evt is not None
    assert commit.sha in evt.payload["commits"]

    # 3. Verify queued match job
    job_stmt = select(Job).where(Job.type == "match")
    job = (await test_db.execute(job_stmt)).scalar_one_or_none()
    assert job is not None
    assert job.payload["project_id"] == project_id
    assert commit.sha in job.payload["commit_shas"]


@pytest.mark.asyncio
async def test_process_push_fetches_missing_files_from_api(
    client: AsyncClient, create_user, test_db: AsyncSession
):
    """When commit files are missing in push payload, fetch details via GitHub API."""
    user, _, headers = await create_user(github_id=605, username="api_fetch_owner")
    repo_owner = "api-org"
    repo_name = f"api-repo-{user.id}"
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=""), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        proj_resp = await client.post(
            "/projects",
            json={"repo_owner": repo_owner, "repo_name": repo_name},
            headers=headers,
        )
        project_id = proj_resp.json()["id"]

    sha = "fff999888777666555444333222111000eeeddd"
    push_payload_no_files = {
        "ref": "refs/heads/main",
        "pusher": {"name": "api_fetch_owner"},
        "commits": [
            {
                "id": sha,
                "message": "fix: update db configuration",
                "timestamp": "2026-11-10T12:30:00Z",
                "author": {"username": "api_fetch_owner"},
                "added": [],
                "modified": [],
                "removed": [],
            }
        ],
    }

    mock_commit_detail = {
        "sha": sha,
        "files": [
            {"filename": "app/db.py", "status": "modified"},
            {"filename": "alembic.ini", "status": "modified"},
        ],
    }

    with patch("app.services.github.fetch_commit", new_callable=AsyncMock, return_value=mock_commit_detail) as mock_fetch:
        await process_webhook_event(project_id, "push", push_payload_no_files, db=test_db)
        assert mock_fetch.called

    c_stmt = select(Commit).where(Commit.project_id == project_id, Commit.sha == sha)
    commit = (await test_db.execute(c_stmt)).scalar_one_or_none()
    assert commit is not None
    assert "app/db.py" in commit.files
    assert "alembic.ini" in commit.files


@pytest.mark.asyncio
async def test_webhook_tampered_body_and_invalid_payloads(client: AsyncClient, create_user):
    """Tampered body signature, invalid JSON, missing repo, and unknown repo are rejected."""
    _, repo_owner, repo_name, secret, _ = await _setup_project(client, create_user)

    original_body = json.dumps({"repository": {"name": repo_name, "owner": {"login": repo_owner}}}).encode("utf-8")
    sig = sign_body(secret, original_body)
    tampered_body = json.dumps({"repository": {"name": repo_name, "owner": {"login": repo_owner}}, "commits": [{"id": "evil"}]}).encode("utf-8")

    tampered_resp = await client.post(
        "/webhooks/github",
        content=tampered_body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig, "X-GitHub-Event": "push"},
    )
    assert tampered_resp.status_code == 401
    assert "Invalid webhook signature" in tampered_resp.json()["detail"]

    bad_json_resp = await client.post(
        "/webhooks/github",
        content=b"{not-json",
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert bad_json_resp.status_code == 400

    missing_repo_resp = await client.post(
        "/webhooks/github",
        content=json.dumps({"zen": "hi"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert missing_repo_resp.status_code == 400

    unknown_repo_resp = await client.post(
        "/webhooks/github",
        content=json.dumps({"repository": {"name": "no-such-repo", "owner": {"login": "nobody"}}}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert unknown_repo_resp.status_code == 404


@pytest.mark.asyncio
async def test_webhook_pull_request_and_workflow_events(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    """Merged pull_request and completed workflow_run webhooks validate signatures and queue judge jobs."""
    user, _, headers = await create_user(github_id=606, username="pr_ci_owner")
    repo_owner = "pr-ci-org"
    repo_name = f"pr-ci-repo-{user.id}"
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Readme"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        proj_resp = await client.post(
            "/projects",
            json={"repo_owner": repo_owner, "repo_name": repo_name},
            headers=headers,
        )
        project_id = proj_resp.json()["id"]
        secret = proj_resp.json()["webhook_secret"]

    await client.post(f"/projects/{project_id}/plan/approve", headers=headers)

    pr_payload = {
        "action": "closed",
        "number": 12,
        "repository": {"name": repo_name, "owner": {"login": repo_owner}},
        "pull_request": {
            "number": 12,
            "merged": True,
            "head": {"ref": "feat/n1-setup"},
            "title": "Finish n1 setup",
            "body": "closes n1",
        },
    }
    pr_bytes = json.dumps(pr_payload).encode("utf-8")
    with patch("app.routers.webhooks.process_webhook_event", new_callable=AsyncMock):
        pr_http = await client.post(
            "/webhooks/github",
            content=pr_bytes,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": sign_body(secret, pr_bytes),
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "delivery-pr-1",
            },
        )
        assert pr_http.status_code == 200
        assert pr_http.json()["event"] == "pull_request"

    await process_webhook_event(project_id, "pull_request", pr_payload, db=test_db)

    pr_evt = (
        await test_db.execute(select(Event).where(Event.project_id == project_id, Event.type == "pull_request_merged"))
    ).scalar_one_or_none()
    assert pr_evt is not None
    assert "n1" in pr_evt.payload["matched_nodes"]

    ci_payload = {
        "action": "completed",
        "repository": {"name": repo_name, "owner": {"login": repo_owner}},
        "workflow_run": {
            "name": "CI",
            "conclusion": "success",
            "head_branch": "feat/n1-setup",
        },
    }
    ci_bytes = json.dumps(ci_payload).encode("utf-8")
    with patch("app.routers.webhooks.process_webhook_event", new_callable=AsyncMock):
        ci_http = await client.post(
            "/webhooks/github",
            content=ci_bytes,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": sign_body(secret, ci_bytes),
                "X-GitHub-Event": "workflow_run",
                "X-GitHub-Delivery": "delivery-ci-1",
            },
        )
        assert ci_http.status_code == 200
        assert ci_http.json()["event"] == "workflow_run"

    await process_webhook_event(project_id, "workflow_run", ci_payload, db=test_db)

    ci_evt = (
        await test_db.execute(select(Event).where(Event.project_id == project_id, Event.type == "workflow_run"))
    ).scalar_one_or_none()
    assert ci_evt is not None
    assert ci_evt.payload["conclusion"] == "success"

    judge_jobs = (
        await test_db.execute(select(Job).where(Job.type == "judge"))
    ).scalars().all()
    assert any(j.payload.get("project_id") == project_id and j.payload.get("pr_merged") is True for j in judge_jobs)
    assert any(j.payload.get("project_id") == project_id and j.payload.get("ci_passed") is True for j in judge_jobs)


@pytest.mark.asyncio
async def test_push_webhook_commit_match_moves_node_in_progress(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    """Push webhook stores commit and match job links commit to ready node, setting in_progress."""
    user, _, headers = await create_user(github_id=607, username="match_owner")
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Readme"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=[]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        proj_resp = await client.post(
            "/projects",
            json={"repo_owner": "match-org", "repo_name": f"match-repo-{user.id}"},
            headers=headers,
        )
        project_id = proj_resp.json()["id"]

    await client.post(f"/projects/{project_id}/plan/approve", headers=headers)
    n1 = (await test_db.execute(select(Node).where(Node.project_id == project_id, Node.key == "n1"))).scalar_one()
    assert n1.status == "ready"

    push_payload = {
        "ref": "refs/heads/main",
        "pusher": {"name": "match_owner"},
        "commits": [
            {
                "id": "1234567890abcdef1234567890abcdef12345678",
                "message": "feat: implement base architecture [n1]",
                "timestamp": "2026-12-06T10:00:00Z",
                "author": {"username": "match_owner"},
                "added": ["backend/app/main.py"],
                "modified": [],
                "removed": [],
            }
        ],
    }
    await process_webhook_event(project_id, "push", push_payload, db=test_db)

    match_job = (await test_db.execute(select(Job).where(Job.type == "match").order_by(Job.id.desc()))).scalars().first()
    assert match_job is not None
    res = await process_match_job(match_job, test_db)
    assert res["matched"][0]["node_key"] == "n1"
    assert res["matched"][0]["method"] == "tag"

    await test_db.refresh(n1)
    assert n1.status == "in_progress"
    link = (await test_db.execute(select(NodeCommit).where(NodeCommit.node_id == n1.id))).scalar_one_or_none()
    assert link is not None
