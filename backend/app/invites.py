
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db import get_db
from app.models import Event, Invite, Member, Project, User
from app.schemas import InviteCreate, InviteResponse

router = APIRouter(tags=["invites"])


def get_expiry(value: str) -> datetime:
    durations = {
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
    }
    if value not in durations:
        raise HTTPException(status_code=400, detail="Invalid expiry period")
    return datetime.now(timezone.utc) + durations[value]


def invite_status(invite: Invite) -> str:
    if invite.status == "pending" and invite.expires_at <= datetime.now(timezone.utc):
        return "expired"
    if invite.status == "pending" and invite.max_uses is not None:
        if invite.uses_count >= invite.max_uses:
            return "expired"
    return invite.status


async def format_invite(db: AsyncSession, invite: Invite) -> InviteResponse:
    inviter = await db.get(User, invite.invited_by_id)
    return InviteResponse(
        id=invite.id,
        project_id=invite.project_id,
        type=invite.type,
        github_username=invite.github_username,
        role=invite.role,
        token=invite.token,
        status=invite_status(invite),
        created_at=invite.created_at,
        expires_at=invite.expires_at,
        max_uses=invite.max_uses,
        uses_count=invite.uses_count,
        invited_by_username=inviter.username if inviter else "Unknown",
        avatar_url=inviter.avatar_url if inviter else None,
        last_sent_at=invite.last_sent_at,
    )


async def get_project_owner(
    project_id: int,
    current_user: User,
    db: AsyncSession,
) -> Project:
    project = await db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the project owner can manage invitations")
    return project


@router.get("/projects/{project_id}/invites", response_model=list[InviteResponse])
async def list_invites(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_project_owner(project_id, current_user, db)

    result = await db.execute(
        select(Invite)
        .where(Invite.project_id == project_id)
        .order_by(Invite.created_at.desc())
    )
    invites = result.scalars().all()

    return [await format_invite(db, invite) for invite in invites]


@router.post(
    "/projects/{project_id}/invites",
    response_model=InviteResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_invite(
    project_id: int,
    body: InviteCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_project_owner(project_id, current_user, db)

    invite_type = body.type.value
    username = body.github_username.strip().lstrip("@") if body.github_username else None

    if invite_type == "username" and not username:
        raise HTTPException(status_code=400, detail="GitHub username is required")

    if invite_type != "username":
        username = None

    if body.role is not None and invite_type == "mentor":
        raise HTTPException(status_code=400, detail="Mentor invitations are view-only")

    if body.max_uses is not None and not 1 <= body.max_uses <= 8:
        raise HTTPException(status_code=400, detail="Maximum uses must be between 1 and 8")

    if invite_type == "username":
        existing = await db.execute(
            select(Invite).where(
                Invite.project_id == project_id,
                Invite.github_username == username,
                Invite.status == "pending",
            )
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="An invitation is already pending for this username")

    expiry = "30d" if invite_type == "mentor" else body.expires_in
    max_uses = 1 if invite_type == "username" else (
        None if invite_type == "mentor" else body.max_uses
    )

    invite = Invite(
        project_id=project_id,
        invited_by_id=current_user.id,
        type=invite_type,
        github_username=username,
        role=body.role.value if body.role else None,
        token=token_urlsafe(32),
        status="pending",
        expires_at=get_expiry(expiry),
        max_uses=max_uses,
        uses_count=0,
        last_sent_at=datetime.now(timezone.utc) if invite_type == "username" else None,
    )

    db.add(invite)
    db.add(Event(
        project_id=project_id,
        type="invite_created",
        payload={"invite_type": invite_type, "created_by": current_user.id},
    ))
    await db.commit()
    await db.refresh(invite)

    return await format_invite(db, invite)


@router.get("/invites/{token}")
async def get_invite(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Invite).where(Invite.token == token)
    )
    invite = result.scalar_one_or_none()

    if not invite:
        raise HTTPException(
            status_code=404,
            detail="Invitation not found"
        )

    check_invite_status(invite)
    await db.commit()

    invite_data = await format_invite(invite, db)

    project = await db.get(Project, invite.project_id)

    if not project:
        raise HTTPException(
            status_code=404,
            detail="Project not found"
        )

    return {
        "invite": invite_data,
        "project": project,
        "invited_by": invite_data["invited_by_username"],
    }

@router.post("/invites/{token}/accept", response_model=InviteResponse)
async def accept_invite(
    token: str,
    body: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Invite).where(Invite.token == token))
    invite = result.scalar_one_or_none()

    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")

    if invite_status(invite) != "pending":
        raise HTTPException(status_code=410, detail="This invitation is no longer valid")

    if invite.type == "username":
        if current_user.username.lower() != (invite.github_username or "").lower():
            raise HTTPException(status_code=403, detail="This invitation is for another GitHub user")

    if invite.type == "mentor":
        raise HTTPException(
            status_code=400,
            detail="Mentor invitations are view-only and cannot be accepted as team membership",
        )

    project = await db.get(Project, invite.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    existing = await db.execute(
        select(Member).where(
            Member.project_id == invite.project_id,
            Member.user_id == current_user.id,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="You are already a project member")

    selected_role = body.get("role") or invite.role
    allowed_roles = {"frontend", "backend", "ai_ml", "security", "devops"}
    if selected_role not in allowed_roles:
        raise HTTPException(status_code=400, detail="Please select a valid project role")

    db.add(Member(
        project_id=invite.project_id,
        user_id=current_user.id,
        role=selected_role,
    ))

    invite.uses_count += 1
    if invite.type == "username" or (
        invite.max_uses is not None and invite.uses_count >= invite.max_uses
    ):
        invite.status = "accepted"

    db.add(Event(
        project_id=invite.project_id,
        type="member_joined",
        payload={
            "user_id": current_user.id,
            "role": selected_role,
            "joined_via_invite": invite.id,
        },
    ))

    await db.commit()
    await db.refresh(invite)

    return await format_invite(db, invite)


@router.post("/invites/{invite_id}/revoke")
async def revoke_invite(
    invite_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    invite = await db.get(Invite, invite_id)
    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")

    await get_project_owner(invite.project_id, current_user, db)

    if invite.status != "pending":
        raise HTTPException(status_code=400, detail="Only pending invitations can be revoked")

    invite.status = "revoked"
    await db.commit()

    return {"status": "revoked", "invite_id": invite_id}


@router.post("/invites/{invite_id}/resend", response_model=InviteResponse)
async def resend_invite(
    invite_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    invite = await db.get(Invite, invite_id)
    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")

    await get_project_owner(invite.project_id, current_user, db)

    if invite_status(invite) != "pending":
        raise HTTPException(status_code=400, detail="Only pending invitations can be resent")

    invite.last_sent_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(invite)

    return await format_invite(db, invite)
