import hmac

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import auth_router
from app.config import settings
from app.db import get_db
from app.routers.demo import router as demo_router
from app.routers.invites import router as invites_router
from app.routers.members import router as members_router
from app.routers.mentor import router as mentor_router
from app.routers.nodes import router as nodes_router
from app.routers.notifications import router as notifications_router
from app.routers.plan import router as plan_router
from app.routers.projects import router as projects_router
from app.routers.share import router as share_router
from app.routers.summary import router as summary_router
from app.routers.tree import router as tree_router
from app.routers.webhooks import router as webhooks_router
from app.services.jobs import run_worker_until_empty

app = FastAPI(
    title=settings.PROJECT_NAME,
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS middleware with configured origins and tunnel regex
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=settings.CORS_ORIGIN_REGEX or None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# Register routers
app.include_router(auth_router)
app.include_router(projects_router)
app.include_router(summary_router)
app.include_router(members_router)
app.include_router(mentor_router)
app.include_router(invites_router)
app.include_router(plan_router)
app.include_router(tree_router)
app.include_router(nodes_router)
app.include_router(notifications_router)
app.include_router(share_router)
app.include_router(webhooks_router)
app.include_router(demo_router)


@app.get("/health")
async def health_check(db: AsyncSession = Depends(get_db)):
    """Health check endpoint checking application and database status."""
    db_status = "ok"
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = f"unreachable: {str(exc)}"

    return {
        "status": "healthy" if db_status == "ok" else "degraded",
        "database": db_status,
        "environment": settings.ENVIRONMENT,
    }


@app.post("/internal/worker/run")
@app.get("/internal/worker/run")
async def run_worker_endpoint(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Drain queued background jobs (for Vercel Cron or serverless triggers)."""
    expected_secret = settings.CRON_SECRET or settings.SECRET_KEY
    auth_header = (request.headers.get("authorization") or "").strip()
    bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    provided_secret = (request.headers.get("x-worker-secret") or bearer_token).strip()

    if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized worker trigger",
        )

    processed = await run_worker_until_empty(db, max_jobs=20)
    return {"status": "ok", "processed": processed}
