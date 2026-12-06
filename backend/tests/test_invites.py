from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Invite, ShareLink


async def _create_test_project(client: AsyncClient, headers: dict, suffix: str = "1") -> int:
    payload = {
        "repo_owner": "testorg",
        "repo_name": f"invite-repo-{suffix}",
        "owner_role": "backend",
    }
    with patch("app.services.github.fetch_readme", new_callable=AsyncMock, return_value="# Readme"), \
         patch("app.services.github.fetch_file_tree", new_callable=AsyncMock, return_value=["app.py"]), \
         patch("app.services.github.register_webhook", new_callable=AsyncMock, return_value={"id": 1}):
        resp = await client.post("/projects", json=payload, headers=headers)
        assert resp.status_code == 201
        return resp.json()["id"]


@pytest.mark.asyncio
async def test_get_invite_returns_nested_payload_expected_by_frontend(
    client: AsyncClient,
    create_user,
):
    owner, _, owner_headers = await create_user(github_id=701, username="invite_owner")
    project_id = await _create_test_project(client, owner_headers, "get")

    create_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "link", "role": "frontend", "expiresIn": "7d", "maxUses": 3},
        headers=owner_headers,
    )
    assert create_resp.status_code == 201
    created = create_resp.json()

    get_resp = await client.get(f"/invites/{created['token']}")
    assert get_resp.status_code == 200
    data = get_resp.json()

    assert set(data.keys()) == {"invite", "project", "invited_by"}
    assert data["invited_by"] == "invite_owner"

    assert data["invite"]["id"] == created["id"]
    assert data["invite"]["token"] == created["token"]
    assert data["invite"]["role"] == "frontend"
    assert data["invite"]["type"] == "link"
    assert data["invite"]["status"] == "pending"
    assert data["invite"]["invited_by_username"] == "invite_owner"

    assert data["project"]["id"] == project_id
    assert data["project"]["owner_id"] == owner.id
    assert data["project"]["repo_owner"] == "testorg"
    assert data["project"]["repo_name"] == "invite-repo-get"
    assert "webhook_secret" not in data["project"]


@pytest.mark.asyncio
async def test_accept_invite_flow_and_validation(
    client: AsyncClient,
    create_user,
):
    _, _, owner_headers = await create_user(github_id=702, username="proj_owner")
    _, _, teammate_headers = await create_user(github_id=703, username="teammate_dev")
    _, _, other_headers = await create_user(github_id=704, username="other_dev")

    project_id = await _create_test_project(client, owner_headers, "accept")

    # 1. Link invite without preset role lets teammate pick a role
    link_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "link", "role": None, "expiresIn": "7d", "maxUses": 1},
        headers=owner_headers,
    )
    assert link_resp.status_code == 201
    link_token = link_resp.json()["token"]

    accept_resp = await client.post(
        f"/invites/{link_token}/accept",
        json={"role": "devops"},
        headers=teammate_headers,
    )
    assert accept_resp.status_code == 200
    accept_data = accept_resp.json()
    assert accept_data["project"]["id"] == project_id
    assert "webhook_secret" not in accept_resp.text
    assert accept_data["member"]["role"] == "devops"
    assert accept_data["member"]["username"] == "teammate_dev"
    assert accept_data["is_mentor"] is False

    # Teammate is now a member and sees project without webhook_secret
    proj_get = await client.get(f"/projects/{project_id}", headers=teammate_headers)
    assert proj_get.status_code == 200
    assert "webhook_secret" not in proj_get.text

    # Link had max_uses=1 so it is now exhausted (410)
    exhausted_get = await client.get(f"/invites/{link_token}")
    assert exhausted_get.status_code == 410

    # 2. Username invite rejects wrong GitHub account with expected detail
    user_invite_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "username", "githubUsername": "@other_dev", "role": "security"},
        headers=owner_headers,
    )
    assert user_invite_resp.status_code == 201
    user_token = user_invite_resp.json()["token"]

    wrong_resp = await client.post(
        f"/invites/{user_token}/accept",
        json={"role": "security"},
        headers=teammate_headers,
    )
    assert wrong_resp.status_code == 403
    assert "Please sign in with that account" in wrong_resp.json()["detail"]

    # Already a member check on teammate_dev via another open link
    link2_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "link", "role": "frontend", "expiresIn": "7d", "maxUses": 2},
        headers=owner_headers,
    )
    assert link2_resp.status_code == 201
    dup_resp = await client.post(
        f"/invites/{link2_resp.json()['token']}/accept",
        json={"role": "frontend"},
        headers=teammate_headers,
    )
    assert dup_resp.status_code == 409
    assert "already in this project" in dup_resp.json()["detail"]

    # Intended user can accept username invite
    ok_resp = await client.post(
        f"/invites/{user_token}/accept",
        json={},
        headers=other_headers,
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["member"]["role"] == "security"


@pytest.mark.asyncio
async def test_resend_and_revoke_invites(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    _, _, owner_headers = await create_user(github_id=706, username="resend_owner")
    _, _, outsider_headers = await create_user(github_id=707, username="outsider_dev")
    project_id = await _create_test_project(client, owner_headers, "resend-revoke")

    create_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "username", "githubUsername": "target_dev", "role": "frontend"},
        headers=owner_headers,
    )
    assert create_resp.status_code == 201
    invite = create_resp.json()
    first_sent_at = invite["last_sent_at"]
    assert first_sent_at is not None

    # Non-owner cannot resend or revoke
    assert (await client.post(f"/invites/{invite['id']}/resend", headers=outsider_headers)).status_code == 403
    assert (await client.post(f"/invites/{invite['id']}/revoke", headers=outsider_headers)).status_code == 403

    # Owner can resend pending invite and last_sent_at updates
    inv_row = (await test_db.execute(select(Invite).where(Invite.id == invite["id"]))).scalar_one()
    old_sent_at = (datetime.now(timezone.utc) - timedelta(minutes=5)).replace(tzinfo=None)
    inv_row.last_sent_at = old_sent_at
    await test_db.commit()

    resend_resp = await client.post(f"/invites/{invite['id']}/resend", headers=owner_headers)
    assert resend_resp.status_code == 200
    resent = resend_resp.json()
    assert resent["status"] == "pending"
    assert resent["last_sent_at"] != old_sent_at.isoformat()

    # Owner can revoke pending invite
    revoke_resp = await client.post(f"/invites/{invite['id']}/revoke", headers=owner_headers)
    assert revoke_resp.status_code == 200
    assert revoke_resp.json()["status"] == "revoked"

    # Double revoke returns 400, resend after revoke returns 410, and token lookup returns 410
    assert (await client.post(f"/invites/{invite['id']}/revoke", headers=owner_headers)).status_code == 400
    assert (await client.post(f"/invites/{invite['id']}/resend", headers=owner_headers)).status_code == 410
    assert (await client.get(f"/invites/{invite['token']}")).status_code == 410


@pytest.mark.asyncio
async def test_max_uses_and_expiry_limits(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    _, _, owner_headers = await create_user(github_id=708, username="limit_owner")
    _, _, u1_headers = await create_user(github_id=709, username="limit_u1")
    _, _, u2_headers = await create_user(github_id=710, username="limit_u2")
    _, _, u3_headers = await create_user(github_id=711, username="limit_u3")
    project_id = await _create_test_project(client, owner_headers, "limits")

    # Max uses validation: 0 and 9 rejected
    assert (
        await client.post(
            f"/projects/{project_id}/invites",
            json={"type": "link", "maxUses": 0},
            headers=owner_headers,
        )
    ).status_code == 400
    assert (
        await client.post(
            f"/projects/{project_id}/invites",
            json={"type": "link", "maxUses": 9},
            headers=owner_headers,
        )
    ).status_code == 400

    # Multi-use link (max_uses=2) allows 2 joins then stops
    link_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "link", "role": "backend", "expiresIn": "24h", "maxUses": 2},
        headers=owner_headers,
    )
    assert link_resp.status_code == 201
    token = link_resp.json()["token"]

    assert (await client.post(f"/invites/{token}/accept", json={}, headers=u1_headers)).status_code == 200
    mid_get = await client.get(f"/invites/{token}")
    assert mid_get.status_code == 200
    assert mid_get.json()["invite"]["uses_count"] == 1
    assert mid_get.json()["invite"]["status"] == "pending"

    assert (await client.post(f"/invites/{token}/accept", json={}, headers=u2_headers)).status_code == 200
    assert (await client.post(f"/invites/{token}/accept", json={}, headers=u3_headers)).status_code == 410
    assert (await client.get(f"/invites/{token}")).status_code == 410

    # Expired username invite does not block re-inviting the same username (case-insensitive)
    u_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "username", "githubUsername": "Limit_U3", "role": "devops"},
        headers=owner_headers,
    )
    assert u_resp.status_code == 201
    u_id = u_resp.json()["id"]

    # Active duplicate still blocked (409)
    dup_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "username", "githubUsername": "limit_u3", "role": "devops"},
        headers=owner_headers,
    )
    assert dup_resp.status_code == 409

    # Expire the pending invite; list_invites shows expired and re-invite succeeds
    inv_row = (await test_db.execute(select(Invite).where(Invite.id == u_id))).scalar_one()
    inv_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await test_db.commit()

    listed = (await client.get(f"/projects/{project_id}/invites", headers=owner_headers)).json()
    assert any(item["id"] == u_id and item["status"] == "expired" for item in listed)

    reinvite = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "username", "githubUsername": "limit_u3", "role": "devops"},
        headers=owner_headers,
    )
    assert reinvite.status_code == 201


@pytest.mark.asyncio
async def test_expired_and_mentor_invites(
    client: AsyncClient,
    create_user,
    test_db: AsyncSession,
):
    _, _, owner_headers = await create_user(github_id=705, username="mentor_owner")
    _, _, mentor_headers = await create_user(github_id=712, username="mentor_user")
    project_id = await _create_test_project(client, owner_headers, "mentor")

    # Mentor invite rejects role assignment
    bad_mentor = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "mentor", "role": "frontend"},
        headers=owner_headers,
    )
    assert bad_mentor.status_code == 400

    # Create mentor invite and verify both /invites/{token} and /view/{token} work
    mentor_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "mentor", "expiresIn": "30d"},
        headers=owner_headers,
    )
    assert mentor_resp.status_code == 201
    mentor = mentor_resp.json()

    # Verify ShareLink record exists
    share_row = (await test_db.execute(select(ShareLink).where(ShareLink.token == mentor["token"]))).scalar_one_or_none()
    assert share_row is not None
    assert share_row.revoked is False

    get_mentor = await client.get(f"/invites/{mentor['token']}")
    assert get_mentor.status_code == 200
    assert get_mentor.json()["invite"]["type"] == "mentor"

    view_mentor = await client.get(f"/view/{mentor['token']}")
    assert view_mentor.status_code == 200
    assert view_mentor.json()["project"]["id"] == project_id

    # Mentor invite cannot be accepted into team membership
    accept_mentor = await client.post(
        f"/invites/{mentor['token']}/accept",
        json={"role": "frontend"},
        headers=mentor_headers,
    )
    assert accept_mentor.status_code == 400

    # Revoking mentor invite also revokes share link
    revoke_resp = await client.post(f"/invites/{mentor['id']}/revoke", headers=owner_headers)
    assert revoke_resp.status_code == 200
    assert (await client.get(f"/invites/{mentor['token']}")).status_code == 410
    assert (await client.get(f"/view/{mentor['token']}")).status_code == 404

    # Revoking via DELETE /projects/{id}/share also revokes a mentor invite
    mentor2_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "mentor", "expiresIn": "30d"},
        headers=owner_headers,
    )
    assert mentor2_resp.status_code == 201
    mentor2_token = mentor2_resp.json()["token"]
    assert (await client.delete(f"/projects/{project_id}/share?token={mentor2_token}", headers=owner_headers)).status_code == 200
    assert (await client.get(f"/invites/{mentor2_token}")).status_code == 410
    assert (await client.get(f"/view/{mentor2_token}")).status_code == 404

    # Expired mentor invite also blocks /view/{token}
    mentor3_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "mentor", "expiresIn": "30d"},
        headers=owner_headers,
    )
    assert mentor3_resp.status_code == 201
    mentor3_token = mentor3_resp.json()["token"]
    m3_row = (await test_db.execute(select(Invite).where(Invite.token == mentor3_token))).scalar_one()
    m3_row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    await test_db.commit()

    assert (await client.get(f"/view/{mentor3_token}")).status_code == 404
    assert (await client.get(f"/invites/{mentor3_token}")).status_code == 410

    # Expired link returns 410 instead of 500 on naive/aware comparison
    exp_resp = await client.post(
        f"/projects/{project_id}/invites",
        json={"type": "link", "expiresIn": "24h", "maxUses": 2},
        headers=owner_headers,
    )
    assert exp_resp.status_code == 201
    exp_token = exp_resp.json()["token"]

    inv_row = (await test_db.execute(select(Invite).where(Invite.token == exp_token))).scalar_one()
    inv_row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    await test_db.commit()

    expired_get = await client.get(f"/invites/{exp_token}")
    assert expired_get.status_code == 410
    assert "expired" in expired_get.json()["detail"].lower()
