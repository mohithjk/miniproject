"""Project invitations and invitation acceptance endpoints."""
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, require_member
from app.db import get_db
from app.models import Event, Member, Project, ProjectInvite, ShareLink, User
from app.schemas import (
    InviteAcceptRequest,
    InviteDetailsResponse,
    InviteProjectResponse,
    MemberResponse,
    ProjectInviteCreate,
    ProjectInviteResponse,
)

router = APIRouter(tags=["invites"])
_EXPIRATION = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
_MAX_PROJECT_MEMBERS = 8


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _invite_response(invite: ProjectInvite, invited_by: User) -> ProjectInviteResponse:
    is_expired = _as_utc(invite.expires_at) <= datetime.now(timezone.utc)
    is_used_up = invite.max_uses is not None and invite.uses_count >= invite.max_uses
    state = invite.status
    if state == "pending" and is_expired:
        state = "expired"
    elif state == "pending" and is_used_up:
        state = "accepted"
    return ProjectInviteResponse(
        id=invite.id,
        project_id=invite.project_id,
        type=invite.type,
        github_username=invite.github_username,
        role=invite.role,
        token=invite.token,
        status=state,
        created_at=invite.created_at,
        expires_at=invite.expires_at,
        max_uses=invite.max_uses,
        uses_count=invite.uses_count,
        invited_by_username=invited_by.username,
        avatar_url=invited_by.avatar_url,
        last_sent_at=invite.last_sent_at,
    )


async def _get_active_invite(db: AsyncSession, token: str, *, lock: bool = False) -> ProjectInvite:
    stmt = select(ProjectInvite).where(ProjectInvite.token == token)
    if lock:
        stmt = stmt.with_for_update()
    invite = (await db.execute(stmt)).scalar_one_or_none()
    if not invite:
        raise HTTPException(status_code=404, detail="Invite link not found or expired")
    if invite.status != "pending":
        raise HTTPException(status_code=410, detail="This invite link is no longer active")
    if _as_utc(invite.expires_at) <= datetime.now(timezone.utc):
        invite.status = "expired"
        await db.commit()
        raise HTTPException(status_code=410, detail="This invite link has expired")
    if invite.max_uses is not None and invite.uses_count >= invite.max_uses:
        invite.status = "accepted"
        await db.commit()
        raise HTTPException(status_code=410, detail="This invite link has reached its maximum number of uses")
    return invite


@router.get("/projects/{id}/invites", response_model=list[ProjectInviteResponse])
async def list_project_invites(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(ProjectInvite, User)
            .join(User, ProjectInvite.invited_by_id == User.id)
            .where(ProjectInvite.project_id == project.id)
            .order_by(ProjectInvite.id.desc())
        )
    ).all()
    return [_invite_response(invite, user) for invite, user in rows]


@router.post(
    "/projects/{id}/invites",
    response_model=ProjectInviteResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_invite(
    id: int,
    body: ProjectInviteCreate,
    current_user: User = Depends(get_current_user),
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    if body.type != "mentor":
        member_count = await db.scalar(select(func.count(Member.id)).where(Member.project_id == project.id))
        if member_count is not None and member_count >= _MAX_PROJECT_MEMBERS:
            raise HTTPException(status_code=400, detail="This project has reached its maximum of 8 members")

    username = body.github_username.strip().lstrip("@") if body.github_username else None
    if username:
        if body.type != "username":
            raise HTTPException(status_code=400, detail="GitHub username is only valid for username invitations")
        existing_member = await db.scalar(
            select(Member.id)
            .join(User, Member.user_id == User.id)
            .where(Member.project_id == project.id, func.lower(User.username) == username.lower())
        )
        if existing_member is not None:
            raise HTTPException(status_code=400, detail=f"@{username} is already a member of this project")
        existing_invite = await db.scalar(
            select(ProjectInvite.id).where(
                ProjectInvite.project_id == project.id,
                ProjectInvite.type == "username",
                func.lower(ProjectInvite.github_username) == username.lower(),
                ProjectInvite.status == "pending",
            )
        )
        if existing_invite is not None:
            raise HTTPException(status_code=400, detail=f"An invite has already been created for @{username}")

    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    max_uses = 1 if body.type == "username" else (None if body.type == "mentor" else body.max_uses)
    invite = ProjectInvite(
        project_id=project.id,
        invited_by_id=current_user.id,
        type=body.type,
        github_username=username,
        role=body.role.value if body.role else None,
        token=token,
        status="pending",
        expires_at=now + _EXPIRATION[body.expires_in],
        max_uses=max_uses,
        uses_count=0,
    )
    db.add(invite)
    if body.type == "mentor":
        db.add(ShareLink(project_id=project.id, token=token, revoked=False))
    db.add(
        Event(
            project_id=project.id,
            type="project_invite_created",
            payload={"invite_type": body.type, "created_by": current_user.id},
        )
    )
    await db.commit()
    await db.refresh(invite)
    return _invite_response(invite, current_user)


@router.get("/invites/{token}", response_model=InviteDetailsResponse)
async def get_invite(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    invite = await _get_active_invite(db, token)
    project = await db.get(Project, invite.project_id)
    invited_by = await db.get(User, invite.invited_by_id)
    if not project or not invited_by:
        raise HTTPException(status_code=404, detail="Invitation is no longer available")
    return InviteDetailsResponse(
        invite=_invite_response(invite, invited_by),
        project=InviteProjectResponse.model_validate(project),
        invited_by=invited_by.username,
    )


@router.post("/invites/{token}/accept")
async def accept_invite(
    token: str,
    body: InviteAcceptRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    invite = await _get_active_invite(db, token, lock=True)
    if invite.type == "mentor":
        raise HTTPException(status_code=400, detail="Mentor invitations provide read-only access and cannot be accepted as a member")
    if invite.github_username and invite.github_username.casefold() != current_user.username.casefold():
        raise HTTPException(
            status_code=403,
            detail=f"Please sign in with that account: @{invite.github_username}",
        )

    project = await db.get(Project, invite.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    existing = await db.scalar(
        select(Member.id).where(Member.project_id == project.id, Member.user_id == current_user.id)
    )
    if existing is not None:
        raise HTTPException(status_code=400, detail="You are already in this project")

    member_count = await db.scalar(select(func.count(Member.id)).where(Member.project_id == project.id))
    if member_count is not None and member_count >= _MAX_PROJECT_MEMBERS:
        raise HTTPException(status_code=400, detail="This project has reached its maximum of 8 members")

    role = invite.role or (body.role.value if body.role else "frontend")
    member = Member(project_id=project.id, user_id=current_user.id, role=role)
    db.add(member)
    invite.uses_count += 1
    if invite.type == "username" or (invite.max_uses is not None and invite.uses_count >= invite.max_uses):
        invite.status = "accepted"
    db.add(
        Event(
            project_id=project.id,
            type="member_joined",
            payload={"user_id": current_user.id, "role": role, "invite_id": invite.id},
        )
    )
    await db.commit()
    await db.refresh(member)
    return {
        "project": InviteProjectResponse.model_validate(project),
        "member": MemberResponse(
            id=member.id,
            project_id=member.project_id,
            user_id=member.user_id,
            role=member.role,
            username=current_user.username,
        ),
    }


@router.post("/invites/{invite_id}/revoke", response_model=ProjectInviteResponse)
async def revoke_invite(
    invite_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    invite = await db.get(ProjectInvite, invite_id)
    if not invite:
        raise HTTPException(status_code=404, detail="Invite not found")
    project = await db.get(Project, invite.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    is_member = project.owner_id == current_user.id or await db.scalar(
        select(Member.id).where(Member.project_id == project.id, Member.user_id == current_user.id)
    ) is not None
    if not is_member:
        raise HTTPException(status_code=403, detail="You must be a project member to revoke this invite")

    invite.status = "revoked"
    if invite.type == "mentor":
        share_link = await db.scalar(select(ShareLink).where(ShareLink.token == invite.token))
        if share_link:
            share_link.revoked = True
    db.add(
        Event(
            project_id=project.id,
            type="project_invite_revoked",
            payload={"invite_id": invite.id, "revoked_by": current_user.id},
        )
    )
    await db.commit()
    await db.refresh(invite)
    invited_by = await db.get(User, invite.invited_by_id)
    return _invite_response(invite, invited_by or current_user)
