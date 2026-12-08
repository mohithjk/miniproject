"""Projects management router for connecting repositories and inspecting project metadata."""
import logging
import secrets
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import decrypt_token, get_current_user, require_member
from app.config import settings
from app.db import get_db
from app.models import Event, Job, Member, Node, Project, User
from app.schemas import (
    AdvanceNodeResponse,
    CheckIdeaChangeResponse,
    ConfirmPivotRequest,
    ConfirmPivotResponse,
    ConfirmUnderstandingRequest,
    ConfirmUnderstandingResponse,
    EdgeSchema,
    NodeSchema,
    ProjectCreate,
    ProjectOwnerResponse,
    ProjectResponse,
    UnderstandingRefineRequest,
)
from app.services import github
from app.services.jobs import run_idea_change_check
from app.services.summary import create_summary_version
from app.services.unlock import (
    advance_node_incremental,
    build_tree_response,
    execute_project_pivot,
    initialize_first_node,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/projects", tags=["projects"])


def _is_local_webhook_url(url: str) -> bool:
    """Return True when the configured webhook target points to a local host."""
    return (urlparse(url).hostname or "").lower() in {"localhost", "127.0.0.1", "0.0.0.0"}


@router.post("", response_model=ProjectOwnerResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Connect a GitHub repository to the coordinator.
    Fetches README and file tree, registers webhook on GitHub, and queues a plan job.
    """
    # 1. Check if repository is already connected
    existing_stmt = select(Project).where(
        Project.repo_owner == body.repo_owner,
        Project.repo_name == body.repo_name,
    )
    existing_res = await db.execute(existing_stmt)
    if existing_res.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Project for repository {body.repo_owner}/{body.repo_name} already exists",
        )

    # 2. Retrieve and decrypt user's GitHub access token
    if not current_user.gh_token_enc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GitHub token missing for user. Please sign in via GitHub OAuth.",
        )
    token = decrypt_token(current_user.gh_token_enc)

    # 3. Fetch README and file tree via GitHub API
    readme_text = await github.fetch_readme(token, body.repo_owner, body.repo_name)
    file_tree = await github.fetch_file_tree(token, body.repo_owner, body.repo_name)
    repository_context = await github.fetch_repository_context(
        token,
        body.repo_owner,
        body.repo_name,
        file_tree,
    )

    # 4. Generate random secret and register repository webhook
    webhook_secret = secrets.token_hex(20)
    webhook_callback_url = f"{settings.WEBHOOK_BASE_URL.rstrip('/')}/webhooks/github"
    webhook_registered = False
    try:
        await github.register_webhook(
            token=token,
            repo_owner=body.repo_owner,
            repo_name=body.repo_name,
            webhook_url=webhook_callback_url,
            webhook_secret=webhook_secret,
        )
        webhook_registered = True
    except HTTPException as exc:
        if settings.ENVIRONMENT == "development" and _is_local_webhook_url(webhook_callback_url):
            logger.warning(
                "Skipping GitHub webhook registration for %s/%s in local development (%s): %s",
                body.repo_owner,
                body.repo_name,
                webhook_callback_url,
                exc.detail,
            )
        else:
            raise

    # 5. Analyze initial project understanding and persist Project
    from ai import ai_interface

    full_repo_context = {"file_tree": file_tree, **(repository_context or {})}
    understanding: dict | None = None
    try:
        understanding = await ai_interface.analyze_project_understanding(
            readme=readme_text or "",
            file_tree=file_tree,
            repository_context=full_repo_context,
        )
    except Exception as exc:
        logger.warning(
            "Initial AI project understanding failed for %s/%s: %s",
            body.repo_owner,
            body.repo_name,
            exc,
        )

    project = Project(
        owner_id=current_user.id,
        repo_owner=body.repo_owner,
        repo_name=body.repo_name,
        readme_text=readme_text,
        repository_context=full_repo_context,
        project_understanding=understanding,
        understanding_confirmed=False,
        webhook_secret=webhook_secret,
        plan_status="draft",
        status="active",
    )
    db.add(project)
    await db.flush()

    # 6. Generate initial README summary (v1)
    await create_summary_version(project=project, db=db, file_tree=file_tree)

    # 7. Add creator as project member
    owner_role = body.owner_role.value if hasattr(body.owner_role, "value") else str(body.owner_role)
    creator_member = Member(
        project_id=project.id,
        user_id=current_user.id,
        role=owner_role,
    )
    db.add(creator_member)

    # 7. Queue 'plan' job
    plan_job = Job(
        type="plan",
        payload={
            "project_id": project.id,
            "readme": readme_text or "",
            "file_tree": file_tree,
            "repository_context": repository_context,
        },
        status="pending",
        attempts=0,
    )
    db.add(plan_job)

    # 8. Log project creation event
    creation_event = Event(
        project_id=project.id,
        type="project_created",
        payload={
            "repo_owner": body.repo_owner,
            "repo_name": body.repo_name,
            "owner_id": current_user.id,
            "webhook_registered": webhook_registered,
        },
    )
    db.add(creation_event)

    await db.commit()
    await db.refresh(project)

    return project


@router.get("", response_model=list[ProjectOwnerResponse | ProjectResponse])
async def list_projects(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all projects where current user is the owner or a member (webhook_secret only for owners)."""
    stmt = (
        select(Project)
        .outerjoin(Member, Project.id == Member.project_id)
        .where(
            (Project.owner_id == current_user.id) | (Member.user_id == current_user.id)
        )
        .distinct()
        .order_by(Project.id.desc())
    )
    result = await db.execute(stmt)
    projects = result.scalars().all()
    return [
        ProjectOwnerResponse.model_validate(project)
        if project.owner_id == current_user.id
        else ProjectResponse.model_validate(project)
        for project in projects
    ]


@router.get("/{id}/next-work")
async def get_next_work(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Use the local AI provider to explain the best next implementation step."""
    from ai import ai_interface

    from app.models import Commit, Node

    node_stmt = select(Node).where(Node.project_id == project.id).order_by(Node.id)
    nodes = (await db.execute(node_stmt)).scalars().all()
    commit_stmt = (
        select(Commit)
        .where(Commit.project_id == project.id)
        .order_by(Commit.committed_at.desc())
        .limit(20)
    )
    commits = (await db.execute(commit_stmt)).scalars().all()

    node_payload = [
        {
            "key": node.key,
            "title": node.title,
            "description": node.description,
            "role": node.role,
            "done_criteria": node.done_criteria,
            "path_hints": node.path_hints,
            "status": node.status,
        }
        for node in nodes
    ]
    commit_payload = [
        {
            "sha": commit.sha,
            "message": commit.message,
            "files": commit.files,
            "author": commit.author_login,
        }
        for commit in commits
    ]
    return await ai_interface.recommend_next_work(node_payload, commit_payload)


@router.get("/{id}", response_model=ProjectOwnerResponse | ProjectResponse)
async def get_project(
    id: int,
    project: Project = Depends(require_member),
    current_user: User = Depends(get_current_user),
):
    """Retrieve details for a project; restrict webhook_secret to the project owner."""
    if project.owner_id == current_user.id:
        return ProjectOwnerResponse.model_validate(project)
    return ProjectResponse.model_validate(project)


async def _ensure_project_understanding(
    project: Project,
    db: AsyncSession,
    user_feedback: str | None = None,
) -> dict:
    """Return existing project_understanding or generate/refine it with AI."""
    from ai import ai_interface

    repo_ctx = project.repository_context or {}
    file_tree = list(repo_ctx.get("file_tree") or [])
    try:
        understanding = await ai_interface.analyze_project_understanding(
            readme=project.readme_text or "",
            file_tree=file_tree,
            repository_context=repo_ctx,
            user_feedback=user_feedback,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not analyze project understanding: {exc}",
        ) from exc

    project.project_understanding = understanding
    await db.commit()
    await db.refresh(project)
    return understanding


@router.get("/{id}/understanding")
async def get_project_understanding(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Return the AI-generated project understanding brief, creating it if missing."""
    if project.project_understanding:
        return project.project_understanding
    return await _ensure_project_understanding(project, db)


@router.post("/{id}/understanding/refine")
async def refine_project_understanding(
    id: int,
    body: UnderstandingRefineRequest,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Update the AI project understanding brief using user corrections or additions."""
    return await _ensure_project_understanding(project, db, user_feedback=body.user_feedback)


@router.post("/{id}/confirm-understanding", response_model=ConfirmUnderstandingResponse)
async def confirm_project_understanding(
    id: int,
    body: ConfirmUnderstandingRequest,
    project: Project = Depends(require_member),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Confirm project understanding (incorporating optional feedback and selected roles),
    then initialize the tree with ONLY the single first ready node.
    """
    if body.user_feedback and body.user_feedback.strip():
        understanding = await _ensure_project_understanding(
            project,
            db,
            user_feedback=body.user_feedback.strip(),
        )
    elif project.project_understanding:
        understanding = dict(project.project_understanding)
    else:
        understanding = await _ensure_project_understanding(project, db)

    confirmed_roles = [r.value for r in body.roles] if body.roles else list(
        understanding.get("suggested_roles") or ["backend", "frontend"]
    )
    understanding = {**understanding, "confirmed_roles": confirmed_roles}
    project.project_understanding = understanding
    project.understanding_confirmed = True
    project.plan_status = "approved"

    # Update current user's member role if they selected a single primary role or none is set
    if body.roles:
        member_stmt = select(Member).where(
            Member.project_id == project.id,
            Member.user_id == current_user.id,
        )
        member = (await db.execute(member_stmt)).scalar_one_or_none()
        if member and member.role not in confirmed_roles:
            member.role = confirmed_roles[0]

    db.add(
        Event(
            project_id=project.id,
            type="understanding_confirmed",
            payload={
                "user_id": current_user.id,
                "confirmed_roles": confirmed_roles,
                "had_feedback": bool(body.user_feedback and body.user_feedback.strip()),
            },
        )
    )
    await db.commit()
    await db.refresh(project)

    try:
        initial_node = await initialize_first_node(project, db)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not generate initial node: {exc}",
        ) from exc

    tree = await build_tree_response(project.id, db)
    return ConfirmUnderstandingResponse(
        project_id=project.id,
        understanding=understanding,
        initial_node=NodeSchema.model_validate(initial_node),
        tree=tree,
    )


@router.post("/{id}/nodes/{node_id}/advance", response_model=AdvanceNodeResponse)
async def advance_project_node(
    id: int,
    node_id: int,
    project: Project = Depends(require_member),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Complete an active node and ask AI to generate the next 1-2 immediate ready nodes,
    connecting them with dotted edges and notifying assigned role owners.
    """
    node = await db.get(Node, node_id)
    if not node or node.project_id != project.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node {node_id} not found in project {project.id}",
        )

    is_proj_owner = project.owner_id == current_user.id
    is_node_owner = node.owner_id is not None and node.owner_id == current_user.id
    if not is_proj_owner and not is_node_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the node owner or project owner can complete and advance this step",
        )

    if node.status not in ["ready", "in_progress"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot advance node with status '{node.status}'. Only 'ready' or 'in_progress' nodes can be advanced.",
        )

    try:
        result = await advance_node_incremental(node.id, db)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not generate next step: {exc}",
        ) from exc

    tree = await build_tree_response(project.id, db)
    return AdvanceNodeResponse(
        completed_node=NodeSchema.model_validate(result["completed_node"]),
        new_nodes=[NodeSchema.model_validate(n) for n in result["new_nodes"]],
        new_edges=[EdgeSchema.model_validate(e) for e in result["new_edges"]],
        project_complete=result["project_complete"],
        tree=tree,
    )


@router.post("/{id}/check-idea-change", response_model=CheckIdeaChangeResponse)
async def check_project_idea_change(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Compare confirmed project understanding against latest README and commits."""
    try:
        result = await run_idea_change_check(project, db, fetch_latest_readme=True)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not check for project idea change: {exc}",
        ) from exc

    return CheckIdeaChangeResponse(
        change_detected=bool(result.get("change_detected", False)),
        confidence=float(result.get("confidence", 0.0)),
        detected_summary=str(result.get("detected_summary", "")),
        question_for_user=str(result.get("question_for_user", "")),
        pending_pivot_prompt=result.get("pending_pivot_prompt"),
    )


@router.post("/{id}/confirm-pivot", response_model=ConfirmPivotResponse)
async def confirm_project_pivot(
    id: int,
    body: ConfirmPivotRequest,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """
    Confirm or dismiss a detected idea change:
    - confirmed=false clears pending_pivot_prompt.
    - confirmed=true archives active tasks, inserts a circular pivot node, revises
      understanding, and creates the first new ready task branching from the pivot node.
    """
    if not body.confirmed:
        project.pending_pivot_prompt = None
        db.add(
            Event(
                project_id=project.id,
                type="pivot_dismissed",
                payload={},
            )
        )
        await db.commit()
        return ConfirmPivotResponse(status="dismissed")

    pending = project.pending_pivot_prompt or {}
    summary = (body.change_summary or pending.get("detected_summary") or "").strip()
    if not summary:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide a summary of the idea change to confirm the pivot.",
        )

    try:
        result = await execute_project_pivot(project, summary, db)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not process project pivot: {exc}",
        ) from exc

    tree = await build_tree_response(project.id, db)
    return ConfirmPivotResponse(
        status="pivoted",
        pivot_node=NodeSchema.model_validate(result["pivot_node"]),
        initial_task_node=NodeSchema.model_validate(result["initial_task_node"]),
        understanding=result["understanding"],
        tree=tree,
    )
