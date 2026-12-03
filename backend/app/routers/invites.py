
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db import get_db
from app.models import Event, Invite, Member, Project, ShareLink, User
from app.schemas import (
    InviteAcceptRequest,
    InviteAcceptResponse,
    InviteCreate,
    InviteDetailResponse,
    InviteProjectInfo,
    InviteResponse,
    MemberResponse,
)

router = APIRouter(tags=["invites"])


def get_expiry(value: str) -> datetime:
    durations = {
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
    }
    if value not in durations:
        raise HTTPException(status_code=400, detail="Invalid expiry duration")
    return datetime.now(timezone.utc) + durations[value]


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _effective_status(invite: Invite) -> str:
    if invite.status == "pending":
        if _as_utc(invite.expires_at) <= datetime.now(timezone.utc):
            return "expired"
        if invite.max_uses is not None and invite.uses_count >= invite.max_uses:
            return "expired"
    return invite.status


async def format_invite(invite: Invite, db: AsyncSession) -> dict:
    inviter = await db.get(User, invite.invited_by_id)

    return {
        "id": invite.id,
        "project_id": invite.project_id,
        "type": invite.type,
        "github_username": invite.github_username,
        "role": invite.role,
        "token": invite.token,
        "status": _effective_status(invite),
        "created_at": invite.created_at,
        "expires_at": invite.expires_at,
        "max_uses": invite.max_uses,
        "uses_count": invite.uses_count,
        "invited_by_username": inviter.username if inviter else "Unknown",
        "avatar_url": getattr(inviter, "avatar_url", None),
        "last_sent_at": invite.last_sent_at,
    }


async def get_owned_project(project_id: int, user: User, db: AsyncSession) -> Project:
    project = await db.get(Project, project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if project.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the project owner can manage invitations")

    return project


async def ensure_invite_active(invite: Invite, db: AsyncSession) -> None:
    if invite.status != "pending":
        raise HTTPException(status_code=410, detail="Invitation is no longer active")

    if _as_utc(invite.expires_at) <= datetime.now(timezone.utc):
        invite.status = "expired"
        await db.commit()
        raise HTTPException(status_code=410, detail="Invitation has expired")

    if invite.max_uses is not None and invite.uses_count >= invite.max_uses:
        invite.status = "expired"
        await db.commit()
        raise HTTPException(status_code=410, detail="Invitation has reached its usage limit")


@router.get("/projects/{project_id}/invites", response_model=list[InviteResponse])
async def list_invites(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_owned_project(project_id, current_user, db)

    result = await db.execute(
        select(Invite)
        .where(Invite.project_id == project_id)
        .order_by(Invite.created_at.desc())
    )
    invites = result.scalars().all()

    return [await format_invite(invite, db) for invite in invites]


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
    await get_owned_project(project_id, current_user, db)

    invite_type = body.type.value
    username = body.github_username.strip().lstrip("@") if body.github_username else None

    if invite_type == "username" and not username:
        raise HTTPException(status_code=400, detail="GitHub username is required")

    if invite_type != "username":
        username = None

    if invite_type == "mentor" and body.role is not None:
        raise HTTPException(status_code=400, detail="Mentor invitations are view-only")

    if body.max_uses is not None and not 1 <= body.max_uses <= 8:
        raise HTTPException(status_code=400, detail="Maximum uses must be between 1 and 8")

    if invite_type == "username":
        result = await db.execute(
            select(Invite).where(
                Invite.project_id == project_id,
                func.lower(Invite.github_username) == username.lower(),
                Invite.status == "pending",
            )
        )
        for existing_invite in result.scalars().all():
            if _effective_status(existing_invite) == "expired":
                existing_invite.status = "expired"
            else:
                raise HTTPException(status_code=409, detail="A pending invitation already exists")

    now = datetime.now(timezone.utc)
    expiry = "30d" if invite_type == "mentor" else body.expires_in
    token = token_urlsafe(32)

    invite = Invite(
        project_id=project_id,
        invited_by_id=current_user.id,
        type=invite_type,
        github_username=username,
        role=body.role.value if body.role else None,
        token=token,
        status="pending",
        created_at=now,
        expires_at=get_expiry(expiry),
        max_uses=1 if invite_type == "username" else (
            None if invite_type == "mentor" else body.max_uses
        ),
        uses_count=0,
        last_sent_at=now if invite_type == "username" else None,
    )

    db.add(invite)
    if invite_type == "mentor":
        db.add(
            ShareLink(
                project_id=project_id,
                token=token,
                revoked=False,
            )
        )
    db.add(
        Event(
            project_id=project_id,
            type="invite_created",
            payload={"invite_type": invite_type, "created_by": current_user.id},
        )
    )
    await db.commit()
    await db.refresh(invite)

    return await format_invite(invite, db)


@router.get("/invites/{token}", response_model=InviteDetailResponse)
async def get_invite(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Invite).where(Invite.token == token)
    )
    invite = result.scalar_one_or_none()

    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")

    await ensure_invite_active(invite, db)

    if invite.type == "mentor":
        share_res = await db.execute(
            select(ShareLink).where(
                ShareLink.project_id == invite.project_id,
                ShareLink.token == invite.token,
            )
        )
        share_link = share_res.scalar_one_or_none()
        if share_link and share_link.revoked:
            invite.status = "revoked"
            await db.commit()
            raise HTTPException(status_code=410, detail="Invitation is no longer active")
        if not share_link:
            db.add(
                ShareLink(
                    project_id=invite.project_id,
                    token=invite.token,
                    revoked=False,
                )
            )
            await db.commit()

    project = await db.get(Project, invite.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    invite_data = await format_invite(invite, db)

    return InviteDetailResponse(
        invite=InviteResponse(**invite_data),
        project=InviteProjectInfo.model_validate(project),
        invited_by=invite_data["invited_by_username"],
    )


@router.post("/invites/{token}/accept", response_model=InviteAcceptResponse)
async def accept_invite(
    token: str,
    body: InviteAcceptRequest = Body(default_factory=InviteAcceptRequest),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Invite).where(Invite.token == token)
    )
    invite = result.scalar_one_or_none()

    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")

    await ensure_invite_active(invite, db)

    if invite.type == "mentor":
        raise HTTPException(status_code=400, detail="Mentor invitations are view-only")

    if invite.type == "username":
        username = (current_user.username or "").lower()
        invited_username = (invite.github_username or "").lower()

        if username != invited_username:
            raise HTTPException(
                status_code=403,
                detail=f"This invite was sent to @{invite.github_username}. Please sign in with that account.",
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
        raise HTTPException(status_code=409, detail="You're already in this project.")

    role = (body.role.value if body.role else None) or invite.role

    valid_roles = {"frontend", "backend", "ai_ml", "security", "devops"}
    if role not in valid_roles:
        raise HTTPException(status_code=400, detail="A valid project role is required")

    member = Member(
        project_id=invite.project_id,
        user_id=current_user.id,
        role=role,
    )

    db.add(member)
    invite.uses_count += 1

    if invite.type == "username" or (
        invite.max_uses is not None and invite.uses_count >= invite.max_uses
    ):
        invite.status = "accepted"

    db.add(
        Event(
            project_id=invite.project_id,
            type="member_joined",
            payload={
                "user_id": current_user.id,
                "role": role,
                "joined_via_invite": invite.id,
            },
        )
    )

    await db.commit()
    await db.refresh(member)

    return InviteAcceptResponse(
        project=InviteProjectInfo.model_validate(project),
        member=MemberResponse(
            id=member.id,
            project_id=member.project_id,
            user_id=member.user_id,
            role=member.role,
            username=current_user.username,
        ),
        is_mentor=False,
    )


@router.post("/invites/{invite_id}/revoke", response_model=InviteResponse)
async def revoke_invite(
    invite_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    invite = await db.get(Invite, invite_id)

    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")

    await get_owned_project(invite.project_id, current_user, db)

    if invite.status != "pending":
        raise HTTPException(status_code=400, detail="Only pending invitations can be revoked")

    invite.status = "revoked"
    if invite.type == "mentor":
        share_res = await db.execute(
            select(ShareLink).where(
                ShareLink.project_id == invite.project_id,
                ShareLink.token == invite.token,
            )
        )
        for share_link in share_res.scalars().all():
            share_link.revoked = True

    await db.commit()
    await db.refresh(invite)

    return await format_invite(invite, db)


@router.post("/invites/{invite_id}/resend", response_model=InviteResponse)
async def resend_invite(
    invite_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    invite = await db.get(Invite, invite_id)

    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")

    await get_owned_project(invite.project_id, current_user, db)
    await ensure_invite_active(invite, db)

    invite.last_sent_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(invite)

    return await format_invite(invite, db)
