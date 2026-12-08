"""Read-only Mentor Dashboard router for watching team projects without write access."""
from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db import get_db
from app.models import Commit, Event, Invite, Node, NodeCommit, Project, ProjectMentor, ShareLink, User
from app.schemas import (
    AIDecisionInfo,
    MentorNodeDetailSummary,
    MentorProjectCardResponse,
    MentorProjectTreeResponse,
    MentorTaskSummary,
    MentorWatchRequest,
    ViewerProjectInfo,
)
from app.services.unlock import build_tree_response, get_project_member_summaries

router = APIRouter(prefix="/mentor", tags=["mentor"])


def _extract_token(raw_value: str) -> str:
    """Extract a share/invite token whether given raw or as a full /view/ or /invite/ URL."""
    cleaned = raw_value.strip()
    if cleaned.startswith(("http://", "https://", "/")):
        path = urlparse(cleaned).path.strip("/")
        if "/" in path:
            return path.split("/")[-1].strip()
        return path
    return cleaned


async def _build_mentor_card(
    project: Project,
    share_token: str | None,
    db: AsyncSession,
) -> MentorProjectCardResponse:
    """Build a read-only MentorProjectCardResponse summarizing progress and who is doing what."""
    tree = await build_tree_response(project.id, db)
    members = await get_project_member_summaries(project.id, db)

    active_tasks = [
        MentorTaskSummary(
            id=n.id,
            key=n.key,
            title=n.title,
            role=n.role,
            node_type=n.node_type,
            status=n.status,
            owner_username=n.owner_username,
            done_at=n.done_at,
        )
        for n in tree.nodes
        if n.status in {"ready", "in_progress"}
    ][:6]

    recent_completed = sorted(
        [
            MentorTaskSummary(
                id=n.id,
                key=n.key,
                title=n.title,
                role=n.role,
                node_type=n.node_type,
                status=n.status,
                owner_username=n.owner_username,
                done_at=n.done_at,
            )
            for n in tree.nodes
            if n.status == "done"
        ],
        key=lambda item: item.done_at.isoformat() if item.done_at else "",
        reverse=True,
    )[:5]

    return MentorProjectCardResponse(
        project_id=project.id,
        repo_owner=project.repo_owner,
        repo_name=project.repo_name,
        status=project.status,
        plan_status=project.plan_status,
        share_token=share_token,
        created_at=project.created_at,
        progress=tree.progress,
        members=members,
        active_tasks=active_tasks,
        recent_completed=recent_completed,
    )


@router.get("/projects", response_model=list[MentorProjectCardResponse])
async def list_mentor_projects(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all projects the signed-in mentor is watching (strictly read-only)."""
    rows = (
        await db.execute(
            select(ProjectMentor, Project)
            .join(Project, ProjectMentor.project_id == Project.id)
            .where(ProjectMentor.user_id == current_user.id)
            .order_by(ProjectMentor.created_at.desc())
        )
    ).all()

    cards: list[MentorProjectCardResponse] = []
    for watch, project in rows:
        cards.append(await _build_mentor_card(project, watch.share_token, db))
    return cards


@router.post("/projects", response_model=MentorProjectCardResponse, status_code=status.HTTP_201_CREATED)
async def watch_project_as_mentor(
    body: MentorWatchRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Attach an existing project to the mentor's watch list via share or mentor invite token."""
    token = _extract_token(body.token)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide a valid mentor invite link or viewer token.",
        )

    share_link = (
        await db.execute(select(ShareLink).where(ShareLink.token == token))
    ).scalar_one_or_none()
    mentor_invite = (
        await db.execute(
            select(Invite).where(Invite.token == token, Invite.type == "mentor")
        )
    ).scalar_one_or_none()

    if mentor_invite:
        expires_at = mentor_invite.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if mentor_invite.status in {"revoked", "expired"} or expires_at <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="This mentor link has expired or been revoked.",
            )

    if share_link and share_link.revoked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This viewer link has been revoked.",
        )

    project_id = share_link.project_id if share_link else (mentor_invite.project_id if mentor_invite else None)
    if project_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active project share or mentor invite matches that token.",
        )

    project = await db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    existing = (
        await db.execute(
            select(ProjectMentor).where(
                ProjectMentor.project_id == project.id,
                ProjectMentor.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()

    if not existing:
        existing = ProjectMentor(
            project_id=project.id,
            user_id=current_user.id,
            share_token=token,
        )
        db.add(existing)
        await db.commit()
        await db.refresh(existing)
    elif token and existing.share_token != token:
        existing.share_token = token
        await db.commit()

    return await _build_mentor_card(project, existing.share_token, db)


@router.delete("/projects/{project_id}")
async def unwatch_project(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Remove a project from the mentor's watch list without altering the project."""
    watch = (
        await db.execute(
            select(ProjectMentor).where(
                ProjectMentor.project_id == project_id,
                ProjectMentor.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if not watch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Watched project not found")

    await db.delete(watch)
    await db.commit()
    return {"status": "removed", "project_id": project_id}


@router.get("/projects/{project_id}/tree", response_model=MentorProjectTreeResponse)
async def get_mentor_project_tree(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve full read-only dependency tree, team roster, and node activity for a watched project."""
    watch = (
        await db.execute(
            select(ProjectMentor).where(
                ProjectMentor.project_id == project_id,
                ProjectMentor.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if not watch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have view access to this project.",
        )

    project = await db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    tree = await build_tree_response(project.id, db)
    members = await get_project_member_summaries(project.id, db)

    # Gather read-only commit counts and latest commit per node
    commit_rows = (
        await db.execute(
            select(NodeCommit.node_id, Commit)
            .join(Commit, NodeCommit.commit_id == Commit.id)
            .join(Node, NodeCommit.node_id == Node.id)
            .where(Node.project_id == project.id)
            .order_by(Commit.committed_at.desc())
        )
    ).all()

    commits_by_node: dict[int, list[Commit]] = {}
    for node_id, commit in commit_rows:
        commits_by_node.setdefault(node_id, []).append(commit)

    # Gather latest AI evaluation events per node
    eval_events = (
        await db.execute(
            select(Event)
            .where(
                Event.project_id == project.id,
                Event.type.in_(["node_evaluated", "judge_completed", "node_judged"]),
            )
            .order_by(Event.id.desc())
        )
    ).scalars().all()
    decision_by_node: dict[int, AIDecisionInfo] = {}
    key_to_id = {n.key: n.id for n in tree.nodes}
    for evt in eval_events:
        payload = evt.payload or {}
        nid = payload.get("node_id") or key_to_id.get(payload.get("node_key"))
        if isinstance(nid, int) and nid not in decision_by_node:
            decision_by_node[nid] = AIDecisionInfo(
                verdict=str(payload.get("verdict", "unknown")),
                confidence=float(payload.get("confidence", 0.0)),
                reason=str(payload.get("reason", "")),
            )

    node_details: dict[int, MentorNodeDetailSummary] = {}
    for node in tree.nodes:
        node_commits = commits_by_node.get(node.id, [])
        latest_commit = node_commits[0] if node_commits else None
        node_details[node.id] = MentorNodeDetailSummary(
            commits_count=len(node_commits),
            latest_commit_message=latest_commit.message if latest_commit else None,
            latest_commit_sha=latest_commit.sha if latest_commit else None,
            latest_ai_decision=decision_by_node.get(node.id),
        )

    return MentorProjectTreeResponse(
        project=ViewerProjectInfo.model_validate(project),
        tree=tree,
        members=members,
        node_details=node_details,
    )
