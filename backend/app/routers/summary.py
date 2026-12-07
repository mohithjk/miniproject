"""Project README summary inspection, editing, regeneration, confirmation, and version history."""
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import decrypt_token, get_current_user, require_member
from app.db import get_db
from app.models import Event, Project, ProjectSummary, User
from app.schemas import (
    ReadmeSummaryResponse,
    SummaryConfirmResponse,
    SummaryRegenerateRequest,
    SummaryUpdateRequest,
    SummaryVersionResponse,
)
from app.services import github
from app.services.jobs import regenerate_draft_plan_for_project
from app.services.summary import create_summary_version, ensure_initial_summary, get_latest_summary

router = APIRouter(prefix="/projects/{id}/summary", tags=["summary"])


async def _refresh_project_from_github(
    project: Project,
    current_user: User,
    db: AsyncSession,
) -> list[str]:
    """Fetch the latest README and file tree from GitHub when an encrypted token is available."""
    token_enc = current_user.gh_token_enc
    if not token_enc and project.owner_id != current_user.id:
        owner = (
            await db.execute(select(User).where(User.id == project.owner_id))
        ).scalar_one_or_none()
        token_enc = owner.gh_token_enc if owner else None

    if not token_enc:
        return []

    try:
        gh_token = decrypt_token(token_enc)
        fresh_readme = await github.fetch_readme(gh_token, project.repo_owner, project.repo_name)
    except (HTTPException, httpx.HTTPError):
        return []

    if fresh_readme is not None:
        project.readme_text = fresh_readme

    try:
        return await github.fetch_file_tree(gh_token, project.repo_owner, project.repo_name)
    except (HTTPException, httpx.HTTPError):
        return []


@router.get("", response_model=ReadmeSummaryResponse)
async def get_summary(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve the latest README summary for a project, generating v1 on demand if absent."""
    return await ensure_initial_summary(project, db)


@router.post("/regenerate", response_model=ReadmeSummaryResponse)
async def regenerate_summary(
    id: int,
    body: SummaryRegenerateRequest,
    project: Project = Depends(require_member),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Re-fetch the project's GitHub README, apply optional team notes, and record a new summary version."""
    file_tree = await _refresh_project_from_github(project, current_user, db)

    latest = await get_latest_summary(project.id, db)
    if not latest:
        latest = await create_summary_version(project=project, db=db, file_tree=file_tree)
        await db.flush()

    new_summary = await create_summary_version(
        project=project,
        db=db,
        file_tree=file_tree,
        notes=body.notes,
        previous_summary=latest,
    )

    if project.summary_confirmed:
        project.summary_confirmed = False
        project.summary_status = "out_of_date"
    else:
        project.summary_status = "pending_confirmation"

    db.add(
        Event(
            project_id=project.id,
            type="summary_regenerated",
            payload={
                "user_id": current_user.id,
                "version": latest.version + 1,
                "has_notes": bool(body.notes.strip()),
            },
        )
    )
    await db.commit()
    await db.refresh(new_summary)
    return new_summary


@router.patch("", response_model=ReadmeSummaryResponse)
async def update_summary(
    id: int,
    body: SummaryUpdateRequest,
    project: Project = Depends(require_member),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Apply user edits to the latest README summary version."""
    summary = await get_latest_summary(project.id, db)
    if not summary:
        summary = await create_summary_version(project=project, db=db)
        await db.flush()

    if body.project_name is not None:
        cleaned_name = body.project_name.strip()
        if not cleaned_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Project name cannot be empty",
            )
        summary.project_name = cleaned_name[:255]

    if body.purpose is not None:
        summary.purpose = body.purpose.strip()

    if body.problem_solved is not None:
        summary.problem_solved = body.problem_solved.strip()

    if body.features is not None:
        summary.features = [item.strip() for item in body.features if item.strip()]

    if body.tech_stack is not None:
        summary.tech_stack = body.tech_stack.model_dump()

    if body.work_by_role is not None:
        summary.work_by_role = body.work_by_role.model_dump()

    if body.uncertain_items is not None:
        summary.uncertain_items = [item.model_dump() for item in body.uncertain_items]

    if body.edited_sections is not None:
        merged_sections = dict(summary.edited_sections or {})
        merged_sections.update(body.edited_sections)
        summary.edited_sections = merged_sections

    summary.edited_by_user = True

    if project.summary_confirmed:
        project.summary_confirmed = False
        project.summary_status = "out_of_date"

    db.add(
        Event(
            project_id=project.id,
            type="summary_updated",
            payload={"user_id": current_user.id, "version": summary.version},
        )
    )
    await db.commit()
    await db.refresh(summary)
    return summary


@router.post("/confirm", response_model=SummaryConfirmResponse)
async def confirm_summary(
    id: int,
    project: Project = Depends(require_member),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Confirm the README summary and ensure an initial draft plan is available."""
    summary = await get_latest_summary(project.id, db)
    if not summary:
        summary = await create_summary_version(project=project, db=db)
        await db.flush()

    now = datetime.now(timezone.utc)
    project.summary_confirmed = True
    project.summary_status = "confirmed"
    project.confirmed_by = current_user.username
    project.confirmed_at = now

    db.add(
        Event(
            project_id=project.id,
            type="summary_confirmed",
            payload={
                "user_id": current_user.id,
                "confirmed_by": current_user.username,
                "version": summary.version,
            },
        )
    )
    await db.commit()

    if project.plan_status == "draft":
        await regenerate_draft_plan_for_project(project, db, summary=summary)

    return SummaryConfirmResponse(
        project_id=project.id,
        summary_status=project.summary_status,
        confirmed_by=current_user.username,
        confirmed_at=now,
    )


@router.get("/versions", response_model=list[SummaryVersionResponse])
async def list_summary_versions(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Return all saved README summary versions for a project, newest first."""
    stmt = (
        select(ProjectSummary)
        .where(ProjectSummary.project_id == project.id)
        .order_by(ProjectSummary.version.desc())
    )
    summaries = (await db.execute(stmt)).scalars().all()
    if not summaries:
        initial = await ensure_initial_summary(project, db)
        summaries = [initial]

    return [
        SummaryVersionResponse(
            version=item.version,
            created_at=item.created_at,
            summary=ReadmeSummaryResponse.model_validate(item),
            notes=item.notes,
        )
        for item in summaries
    ]
