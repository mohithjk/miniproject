"""Tree visualization router for retrieving nodes and edges."""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_member
from app.db import get_db
from app.models import Project
from app.schemas import TreeResponse
from app.services.unlock import build_tree_response

router = APIRouter(tags=["tree"])


@router.get("/projects/{id}/tree", response_model=TreeResponse)
async def get_project_tree(
    id: int,
    project: Project = Depends(require_member),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve full dependency tree (nodes and edges with current states) for UI rendering."""
    return await build_tree_response(project.id, db)
