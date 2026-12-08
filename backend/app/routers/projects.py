"""Projects management router for connecting repositories and inspecting project metadata."""
import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import decrypt_token, get_current_user, require_member
from app.config import settings
from app.db import get_db
from app.models import Event, Job, Member, Project, User
from app.schemas import ProjectCreate, ProjectOwnerResponse, ProjectResponse
from app.services import github
from app.services.summary import create_summary_version

router = APIRouter(prefix="/projects", tags=["projects"])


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
    await github.register_webhook(
        token=token,
        repo_owner=body.repo_owner,
        repo_name=body.repo_name,
        webhook_url=webhook_callback_url,
        webhook_secret=webhook_secret,
    )

    # 5. Persist Project
    project = Project(
        owner_id=current_user.id,
        repo_owner=body.repo_owner,
        repo_name=body.repo_name,
        readme_text=readme_text,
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
