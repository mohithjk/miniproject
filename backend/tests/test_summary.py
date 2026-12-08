from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient


SAMPLE_README = """# CanopyFlow

CanopyFlow helps software teams coordinate dependencies from GitHub commits.

## Features
- Automated README parsing and role-based work breakdown
- Real-time dependency tree progress tracking
- Mentor read-only sharing links

## Tech Stack
Built with Python, FastAPI, SQLAlchemy, PostgreSQL, TypeScript, Next.js, and Docker.
"""


async def _create_project_with_readme(
    client: AsyncClient,
    headers: dict[str, str],
    readme: str | None = SAMPLE_README,
    repo_name: str = "canopy-flow",
) -> dict:
    payload = {
        "repo_owner": "acme-org",
        "repo_name": repo_name,
        "owner_role": "backend",
    }
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=readme), \
         patch(
             "app.services.github.fetch_file_tree",
             new_callable=AsyncMock,
             return_value=["backend/app/main.py", "frontend/app/page.tsx", "Dockerfile"],
         ), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        resp = await client.post("/projects", json=payload, headers=headers)
        assert resp.status_code == 201
        return resp.json()


@pytest.mark.asyncio
async def test_project_creation_generates_summary_and_exposes_status_fields(
    client: AsyncClient,
    create_user,
):
    _, _, owner_headers = await create_user(github_id=801, username="sum_owner")
    created = await _create_project_with_readme(client, owner_headers)
    project_id = created["id"]

    assert created["summary_confirmed"] is False
    assert created["summary_status"] == "pending_confirmation"
    assert created["confirmed_by"] is None
    assert created["confirmed_at"] is None

    summary_resp = await client.get(f"/projects/{project_id}/summary", headers=owner_headers)
    assert summary_resp.status_code == 200
    summary = summary_resp.json()

    assert summary["project_id"] == project_id
    assert summary["version"] == 1
    assert summary["project_name"] == "CanopyFlow"
    assert "coordinate dependencies" in summary["purpose"].lower()
    assert len(summary["features"]) >= 3
    assert "Python" in summary["tech_stack"]["languages"]
    assert "FastAPI" in summary["tech_stack"]["frameworks"]
    assert "Next.js" in summary["tech_stack"]["frameworks"]
    assert "PostgreSQL" in summary["tech_stack"]["databases"]
    assert summary["is_empty"] is False
    assert summary["is_truncated"] is False
    assert "webhook_secret" not in summary_resp.text
    assert "gh_token" not in summary_resp.text


@pytest.mark.asyncio
async def test_summary_edit_regenerate_versions_and_confirm_flow(
    client: AsyncClient,
    create_user,
):
    _, _, owner_headers = await create_user(github_id=802, username="alice_sum")
    # Add bob as a member via owner so he can review/confirm too
    bob, _, member_headers = await create_user(github_id=803, username="bob_sum")
    _, _, outsider_headers = await create_user(github_id=804, username="outsider_sum")

    created = await _create_project_with_readme(client, owner_headers, repo_name="sum-lifecycle")
    project_id = created["id"]

    join_resp = await client.post(
        f"/projects/{project_id}/members",
        json={"role": "frontend", "user_id": bob.id},
        headers=owner_headers,
    )
    assert join_resp.status_code == 201

    # Non-members and unauthenticated requests are rejected across all 5 endpoints
    assert (await client.get(f"/projects/{project_id}/summary")).status_code == 401
    assert (await client.get(f"/projects/{project_id}/summary", headers=outsider_headers)).status_code == 403
    assert (
        await client.patch(
            f"/projects/{project_id}/summary",
            json={"purpose": "hack"},
            headers=outsider_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/projects/{project_id}/summary/regenerate",
            json={"notes": "hack"},
            headers=outsider_headers,
        )
    ).status_code == 403
    assert (
        await client.post(f"/projects/{project_id}/summary/confirm", headers=outsider_headers)
    ).status_code == 403
    assert (
        await client.get(f"/projects/{project_id}/summary/versions", headers=outsider_headers)
    ).status_code == 403

    # 1. PATCH summary edits purpose, uncertain_items answer, and edited_sections
    initial = (await client.get(f"/projects/{project_id}/summary", headers=owner_headers)).json()
    uncertain = initial["uncertain_items"]
    uncertain[0]["user_answer"] = "Use GitHub OAuth with JWT sessions."

    patch_resp = await client.patch(
        f"/projects/{project_id}/summary",
        json={
            "purpose": "Updated purpose edited by team.",
            "uncertain_items": uncertain,
            "edited_sections": {"purpose": True},
        },
        headers=owner_headers,
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["version"] == 1
    assert patched["purpose"] == "Updated purpose edited by team."
    assert patched["edited_by_user"] is True
    assert patched["edited_sections"]["purpose"] is True
    assert patched["uncertain_items"][0]["user_answer"] == "Use GitHub OAuth with JWT sessions."

    # 2. POST regenerate creates v2 with notes and keeps prior user_answer
    regen_resp = await client.post(
        f"/projects/{project_id}/summary/regenerate",
        json={"notes": "Focus on PostgreSQL migrations and web UI only."},
        headers=member_headers,
    )
    assert regen_resp.status_code == 200
    regen = regen_resp.json()
    assert regen["version"] == 2
    assert "Focus on PostgreSQL migrations" in regen["purpose"]
    assert regen["confidence"] == "high"
    assert regen["uncertain_items"][0]["user_answer"] == "Use GitHub OAuth with JWT sessions."

    # 3. GET versions returns newest-first [v2, v1]
    versions_resp = await client.get(f"/projects/{project_id}/summary/versions", headers=owner_headers)
    assert versions_resp.status_code == 200
    versions = versions_resp.json()
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[0]["notes"] == "Focus on PostgreSQL migrations and web UI only."
    assert versions[0]["summary"]["version"] == 2
    assert versions[1]["summary"]["version"] == 1

    # 4. POST confirm updates project status fields and prepares draft plan
    confirm_resp = await client.post(f"/projects/{project_id}/summary/confirm", headers=member_headers)
    assert confirm_resp.status_code == 200
    confirmed = confirm_resp.json()
    assert confirmed["project_id"] == project_id
    assert confirmed["summary_status"] == "confirmed"
    assert confirmed["confirmed_by"] == "bob_sum"
    assert confirmed["confirmed_at"] is not None

    proj_resp = await client.get(f"/projects/{project_id}", headers=owner_headers)
    assert proj_resp.status_code == 200
    proj_data = proj_resp.json()
    assert proj_data["summary_confirmed"] is True
    assert proj_data["summary_status"] == "confirmed"
    assert proj_data["confirmed_by"] == "bob_sum"
    assert proj_data["confirmed_at"] is not None

    # Editing after confirmation marks summary out_of_date
    reedit_resp = await client.patch(
        f"/projects/{project_id}/summary",
        json={"problem_solved": "Refined problem statement."},
        headers=owner_headers,
    )
    assert reedit_resp.status_code == 200
    proj_after = (await client.get(f"/projects/{project_id}", headers=owner_headers)).json()
    assert proj_after["summary_confirmed"] is False
    assert proj_after["summary_status"] == "out_of_date"


@pytest.mark.asyncio
async def test_empty_and_large_readme_and_patch_cors(
    client: AsyncClient,
    create_user,
):
    _, _, headers = await create_user(github_id=805, username="edge_owner")

    # Empty README produces low confidence + is_empty=True, then regenerate with notes fills it
    empty_proj = await _create_project_with_readme(client, headers, readme=None, repo_name="empty-repo")
    empty_sum = (await client.get(f"/projects/{empty_proj['id']}/summary", headers=headers)).json()
    assert empty_sum["is_empty"] is True
    assert empty_sum["confidence"] == "low"

    filled = (
        await client.post(
            f"/projects/{empty_proj['id']}/summary/regenerate",
            json={"notes": "A FastAPI and React project tracker.\n- Track tasks\n- Sync webhooks"},
            headers=headers,
        )
    ).json()
    assert filled["is_empty"] is False
    assert filled["version"] == 2

    # Large README (>16KB) sets is_truncated=True
    huge_readme = "# HugeApp\n\nOverview paragraph.\n\n" + ("Feature detail line.\n" * 1200)
    huge_proj = await _create_project_with_readme(client, headers, readme=huge_readme, repo_name="huge-repo")
    huge_sum = (await client.get(f"/projects/{huge_proj['id']}/summary", headers=headers)).json()
    assert huge_sum["is_truncated"] is True

    # CORS preflight allows PATCH
    cors_resp = await client.options(
        f"/projects/{empty_proj['id']}/summary",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert cors_resp.status_code == 200
    assert "PATCH" in cors_resp.headers.get("access-control-allow-methods", "")


STUDENT_TASK_README_MD = """# Student Task Management System

## Overview
A web-based application designed to help students organize academic activities, manage assignments, track deadlines and monitor daily progress.

## Problem
Students struggle to manage multiple assignments, academic deadlines and personal activities. The system provides a centralized platform to create, update, prioritize and track tasks.

## Key Features
- User registration and login
- Create, edit and delete tasks
- Set task priorities and deadlines
- Categorize tasks based on subjects
- Track pending and completed tasks
- View task progress through a dashboard
- Receive reminders for upcoming deadlines

## Technology Stack
- Frontend: HTML, CSS, JavaScript
- Backend: Node.js and Express.js
- Database: MySQL
- Development tools: Visual Studio Code, Git and GitHub

## Team Roles
- Frontend Developer
- Backend Developer
- Database Developer
- Security Developer
- Testing and DevOps
"""

STUDENT_TASK_README_LABELED = """Project: Student Task Management System

Overview:
A web-based application designed to help students organize academic activities, manage assignments, track deadlines and monitor daily progress.

Problem:
Students struggle to manage multiple assignments, academic deadlines and personal activities. The system provides a centralized platform to create, update, prioritize and track tasks.

Key Features:
- User registration and login
- Create, edit and delete tasks
- Set task priorities and deadlines
- Categorize tasks based on subjects
- Track pending and completed tasks
- View task progress through a dashboard
- Receive reminders for upcoming deadlines

Technology Stack:
- Frontend: HTML, CSS, JavaScript
- Backend: Node.js and Express.js
- Database: MySQL
- Development tools: Visual Studio Code, Git and GitHub

Team Roles:
- Frontend Developer
- Backend Developer
- Database Developer
- Security Developer
- Testing and DevOps
"""


@pytest.mark.asyncio
async def test_student_task_readme_parsing_and_reread_notes_isolation(
    client: AsyncClient,
    create_user,
):
    from app.services.summary import analyze_readme

    _, _, headers = await create_user(github_id=806, username="readme_owner")

    # 1. Verify direct analysis of both Markdown and labeled-heading formats
    for raw_doc in (STUDENT_TASK_README_MD, STUDENT_TASK_README_LABELED):
        parsed = analyze_readme(
            repo_owner="sample-org",
            repo_name="student-tasks",
            readme_text=raw_doc,
        )
        assert parsed["project_name"] == "Student Task Management System"
        assert "organize academic activities" in parsed["purpose"].lower()
        assert "students struggle to manage multiple assignments" in parsed["problem_solved"].lower()
        assert parsed["features"] == [
            "User registration and login",
            "Create, edit and delete tasks",
            "Set task priorities and deadlines",
            "Categorize tasks based on subjects",
            "Track pending and completed tasks",
            "View task progress through a dashboard",
            "Receive reminders for upcoming deadlines",
        ]
        assert {"HTML", "CSS", "JavaScript"}.issubset(set(parsed["tech_stack"]["languages"]))
        assert {"Node.js", "Express.js"}.issubset(set(parsed["tech_stack"]["frameworks"]))
        assert "MySQL" in parsed["tech_stack"]["databases"]
        assert {"Visual Studio Code", "Git", "GitHub"}.issubset(set(parsed["tech_stack"]["tools"]))
        assert parsed["work_by_role"]["frontend"]
        assert parsed["work_by_role"]["backend"]
        assert parsed["work_by_role"]["security"]
        assert parsed["work_by_role"]["devops"]
        assert parsed["work_by_role"]["ai_ml"] == []
        assert parsed["is_empty"] is False

    # 2. Simulate repo connected initially with empty README, then updated on GitHub before clicking Re-read
    created = await _create_project_with_readme(client, headers, readme=None, repo_name="student-tasks-repo")
    project_id = created["id"]

    v1 = (await client.get(f"/projects/{project_id}/summary", headers=headers)).json()
    assert v1["is_empty"] is True
    assert v1["version"] == 1

    # Instruction-only note while README is still empty must NOT become project content
    still_empty = analyze_readme(
        repo_owner="sample-org",
        repo_name="student-tasks-repo",
        readme_text="",
        notes="Please reread the updated README carefully",
    )
    assert still_empty["is_empty"] is True
    assert "please reread" not in still_empty["problem_solved"].lower()
    assert still_empty["features"] == []
    assert still_empty["work_by_role"]["backend"] == []

    # Re-read refreshes README from GitHub and does not copy instruction note into summary sections
    instruction_note = "Please reread the updated README carefully"
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value=STUDENT_TASK_README_MD), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["server.js", "public/app.js"]):
        reread_resp = await client.post(
            f"/projects/{project_id}/summary/regenerate",
            json={"notes": instruction_note},
            headers=headers,
        )
    assert reread_resp.status_code == 200
    v2 = reread_resp.json()

    assert v2["version"] == 2
    assert v2["is_empty"] is False
    assert v2["project_name"] == "Student Task Management System"
    assert "organize academic activities" in v2["purpose"].lower()
    assert "students struggle to manage multiple assignments" in v2["problem_solved"].lower()
    assert len(v2["features"]) == 7
    assert "MySQL" in v2["tech_stack"]["databases"]
    assert v2["work_by_role"]["ai_ml"] == []

    # Note must not contaminate any summary content section
    combined_fields = " ".join(
        [
            v2["purpose"],
            v2["problem_solved"],
            *v2["features"],
            *v2["work_by_role"]["frontend"],
            *v2["work_by_role"]["backend"],
            *v2["work_by_role"]["ai_ml"],
            *v2["work_by_role"]["security"],
            *v2["work_by_role"]["devops"],
        ]
    ).lower()
    assert "please reread" not in combined_fields

    # Version history preserves both v1 and v2 along with the recorded note
    versions = (await client.get(f"/projects/{project_id}/summary/versions", headers=headers)).json()
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[0]["notes"] == instruction_note

    # Missing sections on minimal README show clear missing message instead of generic filler or fake AI tasks
    minimal = analyze_readme(
        repo_owner="sample-org",
        repo_name="tiny-script",
        readme_text="# Tiny Script\n\nA small utility script written in Python.",
        notes="Focus on CLI flags only.",
    )
    assert "not specified in the readme" in minimal["problem_solved"].lower()
    assert "focus on cli flags" not in minimal["problem_solved"].lower()
    assert minimal["features"] == []
    assert minimal["work_by_role"]["ai_ml"] == []
    assert minimal["work_by_role"]["frontend"] == []
    assert all("focus on cli flags" not in item.lower() for items in minimal["work_by_role"].values() for item in items)

