from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient


async def create_project(client: AsyncClient, headers: dict) -> int:
    with (
        patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Invite test"),
        patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["README.md"]),
        patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}),
    ):
        response = await client.post(
            "/projects",
            json={"repo_owner": "invite-owner", "repo_name": "invite-project", "owner_role": "backend"},
            headers=headers,
        )
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.asyncio
async def test_link_invite_acceptance_enforces_uses_and_returns_safe_project(
    client: AsyncClient,
    create_user,
):
    _, _, owner_headers = await create_user(github_id=701, username="invite_owner")
    _, _, first_headers = await create_user(github_id=702, username="first_joiner")
    _, _, second_headers = await create_user(github_id=703, username="second_joiner")
    project_id = await create_project(client, owner_headers)

    created = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "link", "role": "frontend", "expires_in": "7d", "max_uses": 2},
        headers=owner_headers,
    )
    assert created.status_code == 201
    invite = created.json()
    assert invite["type"] == "link"
    assert invite["max_uses"] == 2

    details = await client.get(f"/invites/{invite['token']}")
    assert details.status_code == 200
    assert details.json()["project"]["repo_name"] == "invite-project"
    assert "webhook_secret" not in details.text

    first_accept = await client.post(
        f"/invites/{invite['token']}/accept",
        json={},
        headers=first_headers,
    )
    assert first_accept.status_code == 200
    assert first_accept.json()["member"]["role"] == "frontend"

    second_accept = await client.post(
        f"/invites/{invite['token']}/accept",
        json={"role": "devops"},
        headers=second_headers,
    )
    assert second_accept.status_code == 200

    expired = await client.get(f"/invites/{invite['token']}")
    assert expired.status_code == 410


@pytest.mark.asyncio
async def test_username_invite_is_restricted_and_can_be_revoked(
    client: AsyncClient,
    create_user,
):
    _, _, owner_headers = await create_user(github_id=711, username="invite_owner_2")
    _, _, wrong_headers = await create_user(github_id=712, username="wrong_user")
    _, _, target_headers = await create_user(github_id=713, username="octo-target")
    project_id = await create_project(client, owner_headers)

    created = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "username", "github_username": "@octo-target", "role": "ai_ml"},
        headers=owner_headers,
    )
    assert created.status_code == 201
    invite = created.json()

    wrong_accept = await client.post(
        f"/invites/{invite['token']}/accept",
        json={"role": "frontend"},
        headers=wrong_headers,
    )
    assert wrong_accept.status_code == 403
    assert "Please sign in with that account" in wrong_accept.json()["detail"]

    accepted = await client.post(
        f"/invites/{invite['token']}/accept",
        json={"role": "frontend"},
        headers=target_headers,
    )
    assert accepted.status_code == 200
    assert accepted.json()["member"]["role"] == "ai_ml"

    revoke = await client.post(f"/invites/{invite['id']}/revoke", headers=owner_headers)
    assert revoke.status_code == 200
    assert revoke.json()["status"] == "revoked"


@pytest.mark.asyncio
async def test_mentor_invite_creates_expiring_revocable_viewer_link(
    client: AsyncClient,
    create_user,
):
    _, _, owner_headers = await create_user(github_id=721, username="invite_owner_3")
    project_id = await create_project(client, owner_headers)
    created = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "mentor", "expires_in": "30d"},
        headers=owner_headers,
    )
    assert created.status_code == 201
    invite = created.json()

    viewer = await client.get(f"/view/{invite['token']}")
    assert viewer.status_code == 200
    assert viewer.json()["project"]["repo_name"] == "invite-project"

    revoke = await client.post(f"/invites/{invite['id']}/revoke", headers=owner_headers)
    assert revoke.status_code == 200
    assert (await client.get(f"/view/{invite['token']}")).status_code == 404


@pytest.mark.asyncio
async def test_full_project_can_create_mentor_invite_but_not_member_invite(
    client: AsyncClient,
    create_user,
):
    _, _, owner_headers = await create_user(github_id=731, username="full_project_owner")
    project_id = await create_project(client, owner_headers)

    for index in range(7):
        user, _, _ = await create_user(github_id=740 + index, username=f"full_member_{index}")
        added = await client.post(
            f"/projects/{project_id}/members",
            json={"user_id": user.id, "role": "frontend"},
            headers=owner_headers,
        )
        assert added.status_code == 201

    member_invite = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "link", "role": "frontend"},
        headers=owner_headers,
    )
    assert member_invite.status_code == 400

    mentor_invite = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "mentor"},
        headers=owner_headers,
    )
    assert mentor_invite.status_code == 201
