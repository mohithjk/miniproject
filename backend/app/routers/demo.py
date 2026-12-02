from fastapi import APIRouter
from pydantic import BaseModel, Field

from ai import ai_interface

router = APIRouter(prefix="/demo", tags=["demo"])


class DemoPlanRequest(BaseModel):
    readme: str = Field(default="")
    file_tree: list[str] = Field(default_factory=list)


class DemoNextWorkRequest(BaseModel):
    nodes: list[dict] = Field(default_factory=list)
    commits: list[dict] = Field(default_factory=list)


@router.post("/plan")
async def generate_demo_plan(body: DemoPlanRequest):
    """Generate an Ollama plan without GitHub authentication."""
    return await ai_interface.generate_plan(
        readme=body.readme,
        file_tree=body.file_tree,
        repository_context={"mode": "local_demo", "source": "user_supplied"},
    )


@router.post("/next-work")
async def recommend_demo_next_work(body: DemoNextWorkRequest):
    """Recommend next work using Ollama without GitHub authentication."""
    return await ai_interface.recommend_next_work(body.nodes, body.commits)
