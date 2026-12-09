"""Projects management router for connecting repositories and inspecting project metadata."""
import logging
import secrets
from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import decrypt_token, get_current_user, require_member
from app.config import resolve_webhook_base_url, settings
from app.db import get_db
from app.models import Commit, Event, Job, Member, Node, NodeCommit, Project, User
from app.schemas import (
    AdvanceNodeResponse,
    CheckIdeaChangeResponse,
    CodeCheckItemSchema,
    ConfirmPivotRequest,
    ConfirmPivotResponse,
    ConfirmUnderstandingRequest,
    ConfirmUnderstandingResponse,
    CreateGithubRepoProjectRequest,
    EdgeSchema,
    GithubRepoResponse,
    MatchedCommitDetail,
    NodeSchema,
    ProjectCreate,
    ProjectOwnerResponse,
    ProjectResponse,
    UnderstandingRefineRequest,
    VerifyNodePushResponse,
)
from app.services import github
from app.services.jobs import drain_pending_jobs_in_background, run_idea_change_check
from app.services.notify import create_notification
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
    request: Request,
    body: ProjectCreate,
    background_tasks: BackgroundTasks,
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
    webhook_base_url = resolve_webhook_base_url(settings.WEBHOOK_BASE_URL, request)
    webhook_callback_url = f"{webhook_base_url}/webhooks/github"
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

    if settings.INLINE_WORKER:
        background_tasks.add_task(drain_pending_jobs_in_background, 5)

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


@router.get("/github/repos", response_model=list[GithubRepoResponse])
async def list_github_repositories(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List the authenticated user's GitHub repositories and flag which are already connected."""
    if not current_user.gh_token_enc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GitHub token missing for user. Please sign in via GitHub OAuth.",
        )

    token = decrypt_token(current_user.gh_token_enc)
    repos = await github.list_user_repos(token)

    project_stmt = (
        select(Project)
        .outerjoin(Member, Project.id == Member.project_id)
        .where((Project.owner_id == current_user.id) | (Member.user_id == current_user.id))
        .distinct()
    )
    existing_projects = (await db.execute(project_stmt)).scalars().all()
    connected_lookup = {
        (project.repo_owner.lower(), project.repo_name.lower()): project.id
        for project in existing_projects
    }

    return [
        GithubRepoResponse(
            **repo,
            connected_project_id=connected_lookup.get(
                (repo["owner"].lower(), repo["name"].lower())
            ),
        )
        for repo in repos
    ]


@router.post("/github/repos", response_model=ProjectOwnerResponse, status_code=status.HTTP_201_CREATED)
async def create_github_repository_project(
    request: Request,
    body: CreateGithubRepoProjectRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new GitHub repository, commit the user's README.md for the plan,
    analyze project understanding, connect it as a CodeCanopy project, and queue planning.
    """
    if not current_user.gh_token_enc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GitHub token missing for user. Please sign in via GitHub OAuth.",
        )
    token = decrypt_token(current_user.gh_token_enc)

    # 1. Create the repository on GitHub
    created_repo = await github.create_repository(
        token=token,
        name=body.repo_name,
        description=body.description.strip(),
        private=body.private,
    )
    repo_owner = created_repo["owner"]
    repo_name = created_repo["name"]

    # 2. Commit README.md so GitHub and the AI planner both have the project plan spec
    readme_text = body.readme_content.strip()
    await github.create_or_update_readme(
        token=token,
        repo_owner=repo_owner,
        repo_name=repo_name,
        content=readme_text,
    )

    # 3. Guard against duplicate project record
    existing_stmt = select(Project).where(
        Project.repo_owner == repo_owner,
        Project.repo_name == repo_name,
    )
    if (await db.execute(existing_stmt)).scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Project for repository {repo_owner}/{repo_name} already exists",
        )

    # 4. Register repository webhook (tolerating localhost in development)
    webhook_secret = secrets.token_hex(20)
    webhook_base_url = resolve_webhook_base_url(settings.WEBHOOK_BASE_URL, request)
    webhook_callback_url = f"{webhook_base_url}/webhooks/github"
    webhook_registered = False
    try:
        await github.register_webhook(
            token=token,
            repo_owner=repo_owner,
            repo_name=repo_name,
            webhook_url=webhook_callback_url,
            webhook_secret=webhook_secret,
        )
        webhook_registered = True
    except HTTPException as exc:
        if settings.ENVIRONMENT == "development" and _is_local_webhook_url(webhook_callback_url):
            logger.warning(
                "Skipping GitHub webhook registration for %s/%s in local development (%s): %s",
                repo_owner,
                repo_name,
                webhook_callback_url,
                exc.detail,
            )
        else:
            raise

    # 5. Analyze initial project understanding and persist Project
    from ai import ai_interface

    file_tree = ["README.md"]
    repository_context = {
        "default_branch": created_repo.get("default_branch", "main"),
        "selected_paths": ["README.md"],
        "source_excerpts": {"README.md": readme_text[:6000]},
    }
    full_repo_context = {"file_tree": file_tree, **repository_context}
    understanding: dict | None = None
    try:
        understanding = await ai_interface.analyze_project_understanding(
            readme=readme_text,
            file_tree=file_tree,
            repository_context=full_repo_context,
        )
    except Exception as exc:
        logger.warning(
            "Initial AI project understanding failed for %s/%s: %s",
            repo_owner,
            repo_name,
            exc,
        )

    project = Project(
        owner_id=current_user.id,
        repo_owner=repo_owner,
        repo_name=repo_name,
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

    await create_summary_version(project=project, db=db, file_tree=file_tree)

    owner_role = body.owner_role.value if hasattr(body.owner_role, "value") else str(body.owner_role)
    db.add(
        Member(
            project_id=project.id,
            user_id=current_user.id,
            role=owner_role,
        )
    )

    db.add(
        Job(
            type="plan",
            payload={
                "project_id": project.id,
                "readme": readme_text,
                "file_tree": file_tree,
                "repository_context": repository_context,
            },
            status="pending",
            attempts=0,
        )
    )

    db.add(
        Event(
            project_id=project.id,
            type="project_created",
            payload={
                "repo_owner": repo_owner,
                "repo_name": repo_name,
                "owner_id": current_user.id,
                "created_new_repo": True,
                "webhook_registered": webhook_registered,
            },
        )
    )

    await db.commit()
    await db.refresh(project)

    if settings.INLINE_WORKER:
        background_tasks.add_task(drain_pending_jobs_in_background, 5)

    return project


@router.get("/{id}/next-work")
async def get_next_work(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Use the Groq AI provider to explain the best next implementation step."""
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


@router.post("/{id}/nodes/{node_id}/verify-push", response_model=VerifyNodePushResponse)
async def verify_node_pushed_code(
    id: int,
    node_id: int,
    project: Project = Depends(require_member),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Pull the latest pushed commits and code diffs from GitHub, link relevant commits
    to the task node, check CI workflow status, and run Groq AI code verification/testing
    against the task's done criteria before the owner confirms and advances the flowchart.
    """
    node = await db.get(Node, node_id)
    if not node or node.project_id != project.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node {node_id} not found in project {project.id}",
        )

    if node.status not in ["ready", "in_progress"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot test pushed code for node with status '{node.status}'.",
        )

    token_enc = current_user.gh_token_enc
    if not token_enc and project.owner_id != current_user.id:
        owner_user = await db.get(User, project.owner_id)
        token_enc = owner_user.gh_token_enc if owner_user else None

    if not token_enc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GitHub token missing. Please sign in with GitHub to sync and test pushed code.",
        )

    token = decrypt_token(token_enc)
    recent_commits = await github.list_recent_commits(
        token=token,
        repo_owner=project.repo_owner,
        repo_name=project.repo_name,
        limit=10,
    )

    node_owner_username: str | None = None
    if node.owner_id:
        owner_row = await db.get(User, node.owner_id)
        if owner_row:
            node_owner_username = owner_row.username.lower()

    # Fetch commit details (files + patches) for the latest pushed commits
    commits_for_ai: list[dict] = []
    code_diffs: list[dict] = []
    linked_commits: list[MatchedCommitDetail] = []
    norm_hints = [h.strip("/").lower() for h in (node.path_hints or []) if h and h.strip()]

    # Inspect up to the 5 most recent commits to keep GitHub + LLM calls fast and focused
    for rc in recent_commits[:5]:
        sha = rc["sha"]
        detail = None
        try:
            detail = await github.fetch_commit(
                token=token,
                repo_owner=project.repo_owner,
                repo_name=project.repo_name,
                sha=sha,
            )
        except Exception as exc:
            logger.warning("Could not fetch commit detail %s: %s", sha[:7], exc)

        raw_files = (detail.get("files") if isinstance(detail, dict) else None) or []
        file_names = [f["filename"] for f in raw_files if isinstance(f, dict) and f.get("filename")]

        # Persist commit if not yet stored
        existing_commit = (
            await db.execute(
                select(Commit).where(Commit.project_id == project.id, Commit.sha == sha)
            )
        ).scalar_one_or_none()
        if not existing_commit:
            ts_str = rc.get("committed_at")
            try:
                committed_at = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
            except Exception:
                committed_at = datetime.now(timezone.utc)
            existing_commit = Commit(
                project_id=project.id,
                sha=sha,
                author_login=rc.get("author_login"),
                message=rc.get("message") or "",
                files=file_names,
                committed_at=committed_at,
            )
            db.add(existing_commit)
            await db.flush()
        elif file_names and not existing_commit.files:
            existing_commit.files = file_names

        # Determine relevance to this task node
        msg_lower = (existing_commit.message or "").lower()
        key_mentioned = node.key.lower() in msg_lower
        hint_matched = bool(
            norm_hints
            and any(
                fn.strip("/").lower().startswith(hint) or hint in fn.strip("/").lower()
                for fn in file_names
                for hint in norm_hints
            )
        )
        author_matched = bool(
            node_owner_username
            and existing_commit.author_login
            and existing_commit.author_login.lower() == node_owner_username
        )

        # Always include matching commits, plus the latest 2 commits as fallback context
        is_relevant = key_mentioned or hint_matched or author_matched or len(commits_for_ai) < 2
        if not is_relevant:
            continue

        method = "tag" if key_mentioned else ("path" if hint_matched else "push_sync")
        confidence = 0.95 if key_mentioned else (0.85 if hint_matched else 0.7)

        existing_link = (
            await db.execute(
                select(NodeCommit).where(
                    NodeCommit.node_id == node.id,
                    NodeCommit.commit_id == existing_commit.id,
                )
            )
        ).scalar_one_or_none()
        if not existing_link:
            db.add(
                NodeCommit(
                    node_id=node.id,
                    commit_id=existing_commit.id,
                    confidence=confidence,
                    method=method,
                )
            )
            await db.flush()

        linked_commits.append(
            MatchedCommitDetail(
                commit_id=existing_commit.id,
                sha=existing_commit.sha,
                message=existing_commit.message,
                author_login=existing_commit.author_login,
                confidence=existing_link.confidence if existing_link else confidence,
                method=existing_link.method if existing_link else method,
            )
        )
        commits_for_ai.append(
            {
                "sha": existing_commit.sha[:7],
                "author": existing_commit.author_login,
                "message": existing_commit.message,
                "files": file_names,
            }
        )
        for fobj in raw_files[:8]:
            if not isinstance(fobj, dict) or not fobj.get("filename"):
                continue
            code_diffs.append(
                {
                    "commit": existing_commit.sha[:7],
                    "filename": fobj["filename"],
                    "status": fobj.get("status", "modified"),
                    "additions": fobj.get("additions", 0),
                    "deletions": fobj.get("deletions", 0),
                    "patch": str(fobj.get("patch") or "")[:2500],
                }
            )

    if linked_commits and node.status == "ready":
        node.status = "in_progress"

    ci_status = await github.fetch_latest_workflow_status(
        token=token,
        repo_owner=project.repo_owner,
        repo_name=project.repo_name,
    )

    from ai import ai_interface

    try:
        test_result = await ai_interface.test_pushed_code(
            node={
                "key": node.key,
                "title": node.title,
                "description": node.description,
                "role": node.role,
                "done_criteria": node.done_criteria,
                "path_hints": node.path_hints or [],
            },
            commits=commits_for_ai,
            code_diffs=code_diffs,
            ci_status=ci_status,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not test pushed code with AI: {exc}",
        ) from exc

    passed = bool(test_result.get("passed", False))
    verdict = str(test_result.get("verdict", "done" if passed else "not_done"))
    confidence = float(test_result.get("confidence", 0.0))
    summary_text = str(test_result.get("summary", ""))
    checks = [CodeCheckItemSchema.model_validate(item) for item in (test_result.get("checks") or [])]
    missing_items = list(test_result.get("missing_items") or [])

    db.add(
        Event(
            project_id=project.id,
            type="node_evaluated",
            payload={
                "node_id": node.id,
                "node_key": node.key,
                "passed": passed,
                "verdict": verdict,
                "confidence": confidence,
                "reason": summary_text,
                "checks": [c.model_dump() for c in checks],
                "missing_items": missing_items,
                "ci_status": ci_status,
                "tested_by": current_user.username,
            },
        )
    )

    if passed:
        recipient_id = node.owner_id or project.owner_id
        if recipient_id:
            await create_notification(
                db=db,
                user_id=recipient_id,
                project_id=project.id,
                node_id=node.id,
                message=f"Code tests passed for [{node.key}] '{node.title}'. Confirm to run the next flowchart step.",
            )

    await db.commit()
    await db.refresh(node)

    return VerifyNodePushResponse(
        node_id=node.id,
        node_key=node.key,
        node_status=node.status,
        passed=passed,
        verdict=verdict,
        confidence=confidence,
        summary=summary_text,
        checks=checks,
        missing_items=missing_items,
        ci_status=ci_status,
        commits_checked=linked_commits,
        ready_to_confirm=passed,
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

    matched_commits = (
        await db.execute(
            select(Commit)
            .join(NodeCommit, NodeCommit.commit_id == Commit.id)
            .where(NodeCommit.node_id == node.id)
            .order_by(Commit.committed_at.desc())
            .limit(5)
        )
    ).scalars().all()
    latest_diff = "\n".join(
        f"Commit {c.sha[:7]} ({c.author_login or 'dev'}): {c.message} [files: {', '.join(c.files or [])}]"
        for c in matched_commits
    ) or None

    try:
        result = await advance_node_incremental(node.id, db, latest_diff=latest_diff)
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
