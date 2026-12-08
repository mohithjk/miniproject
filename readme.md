# AI Project Coordinator (CodeCanopy)

Autonomous full-stack project coordinator that connects to GitHub repositories, summarizes repository READMEs into structured plans, generates interactive dependency DAGs of specialized role tasks (`frontend`, `backend`, `ai_ml`, `security`, `devops`), ingests signed GitHub webhooks (HMAC-SHA256), matches commits, evaluates completion signals, atomically unlocks downstream tasks, and notifies role owners.

---

## Architecture Overview

- **Backend**: FastAPI (Python 3.12), SQLAlchemy 2.0 (`asyncpg`), Alembic migrations
- **Database**: PostgreSQL 16 (local via Docker or cloud via Neon Postgres) with SQLite fallback for tests/local dev
- **Background Queue**: PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` asynchronous worker (`plan`, `match`, `judge` jobs)
- **Frontend**: Next.js 15 (App Router, React 19, TypeScript), Tailwind CSS, `@xyflow/react` + `dagre` for DAG visualization, `framer-motion`
- **Security**: HMAC-SHA256 webhook verification, Fernet GitHub token encryption at rest, JWT Bearer authentication, in-memory rate limiting, and revocable read-only mentor viewer links

---

## Repository Structure

```text
.
├── backend/         # FastAPI API, background worker, Alembic migrations, Docker setup, pytest suite
├── frontend/        # CodeCanopy Next.js 15 web app and Node integration tests
├── scripts/         # Webhook replay utility
├── simulator/       # Sample commit history and webhook simulator
├── neon.ts          # Neon Postgres branch configuration
└── .github/         # CI workflows (Ruff + Pytest)
```

---

## Prerequisites

- **Python 3.12+** (for running the backend locally)
- **Node.js 20+** and **npm** (for running the frontend)
- **PostgreSQL 16** / **Neon Postgres** (or **Docker & Docker Compose** for containerized backend runs)

---

## Running the Backend

### 1. Configure `backend/.env`
Create `backend/.env` with your database and auth settings:

```env
# Option A: Neon Postgres (use postgresql+asyncpg:// and ssl=require)
DATABASE_URL=postgresql+asyncpg://<user>:<password>@<neon-host>/<db>?ssl=require

# Option B: Local PostgreSQL
# DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ai_coordinator

# Option C: Quick local SQLite (no Postgres required)
# DATABASE_URL=sqlite+aiosqlite:///./dev.db

SECRET_KEY=replace_with_a_32_plus_char_secret_key
FERNET_KEY=3DrM-CaUx0MNUkhT9A4YIqj6815bNjImM_rxdnkfa20=
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173
WEBHOOK_BASE_URL=http://localhost:8000

# GitHub OAuth (required for live GitHub login)
GITHUB_CLIENT_ID=
GITHUB_CLIENT_SECRET=
GITHUB_REDIRECT_URI=http://localhost:8000/auth/github/callback

# Optional outbound notifications
DISCORD_WEBHOOK_URL=
SLACK_WEBHOOK_URL=
```

### Option A: Local Python Environment (Recommended with Neon or SQLite)
1. Create a virtual environment and install dependencies:
   ```bash
   cd backend
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Apply database migrations:
   ```bash
   alembic upgrade head
   ```
3. Start the FastAPI server:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```
4. In a separate terminal, start the background worker:
   ```bash
   cd backend
   source .venv/bin/activate
   python -m app.worker
   ```

### Option B: Docker Compose
Starts PostgreSQL 16, runs Alembic migrations automatically, and launches both the FastAPI server and background worker:
```bash
cd backend
docker compose up --build
```

- **API**: `http://localhost:8000`
- **Health check**: `http://localhost:8000/health`
- **Swagger UI**: `http://localhost:8000/docs`

For more backend details, see [backend/README.md](backend/README.md).

---

## Running the Frontend (CodeCanopy)

### 1. Configure `frontend/.env.local`
Create `frontend/.env.local`:

```env
# Connect to the live backend (local or hosted)
NEXT_PUBLIC_USE_MOCK=false
NEXT_PUBLIC_API_URL=http://localhost:8000
```

To preview the UI without running the backend, set `NEXT_PUBLIC_USE_MOCK=true` instead.

### 2. Install dependencies and start the dev server
```bash
cd frontend
npm install
npm run dev
```
- **Web App**: `http://localhost:3000`

---

## Running Tests and Linting

### Backend
```bash
cd backend
pytest -v
ruff check .
```

### Frontend
```bash
cd frontend
node --test tests/*.test.mjs
npm run lint
npm run build
```

---

## Webhook Simulation and Demo

To simulate signed GitHub webhook traffic from sample commits:
```bash
python scripts/replay_webhooks.py --secret <YOUR_PROJECT_WEBHOOK_SECRET> --file simulator/sample_commits.json
```
Options:
- `--url`: Webhook endpoint (default: `http://localhost:8000/webhooks/github`)
- `--delay`: Delay in seconds between simulated commits (default: `0.5`)
- `--event`: Webhook event type (`push`, `ping`, or `all`)

---

## API Reference

### Authentication & Health
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Health check returning application and database connectivity status |
| `GET` | `/auth/github/login` | Redirects to GitHub OAuth authorization URL |
| `GET` | `/auth/github/callback` | Exchanges OAuth code for JWT token and persists encrypted GitHub token |

### Projects & Members
| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/projects` | Connect a GitHub repository, register webhook, queue plan job |
| `GET` | `/projects` | List all projects where current user is owner or member |
| `GET` | `/projects/{id}` | Inspect repository metadata and connection status |
| `GET` | `/projects/{id}/members` | List members and their assigned roles (`frontend`, `backend`, `ai_ml`, `security`, `devops`) |
| `POST` | `/projects/{id}/members` | Join or add member with a designated role |
| `PATCH` | `/projects/{id}/members/{user_id}` | Update member role (self or project owner) |
| `DELETE` | `/projects/{id}/members/{user_id}` | Remove member from project (project owner only) |

### Invitations
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/projects/{project_id}/invites` | List invitations for a project (project owner only) |
| `POST` | `/projects/{project_id}/invites` | Create a `username`, `link`, or view-only `mentor` invitation |
| `GET` | `/invites/{token}` | Inspect an active invitation and project summary |
| `POST` | `/invites/{token}/accept` | Accept a teammate invitation and join with a role |
| `POST` | `/invites/{invite_id}/revoke` | Revoke a pending invitation (project owner only) |
| `POST` | `/invites/{invite_id}/resend` | Update resend timestamp for a pending invitation (project owner only) |

### README Summary
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/projects/{id}/summary` | Get latest README summary (generates v1 on demand) |
| `POST` | `/projects/{id}/summary/regenerate` | Re-fetch GitHub README, apply team notes, and save a new version |
| `PATCH` | `/projects/{id}/summary` | Save manual user edits to the latest summary |
| `POST` | `/projects/{id}/summary/confirm` | Confirm summary and generate/update the draft plan |
| `GET` | `/projects/{id}/summary/versions` | List all saved summary versions (newest first) |

### Plan Review
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/projects/{id}/plan` | View current draft or approved plan tree |
| `PUT` | `/projects/{id}/plan` | Edit draft DAG (validates no cycles, valid roles, node count 3–40) |
| `POST` | `/projects/{id}/plan/approve` | Approve draft plan: activates tree, creates nodes and edges |
| `POST` | `/projects/{id}/plan/retry` | Retry plan generation if planning previously failed |

### Dependency Tree & Nodes
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/projects/{id}/tree` | Full dependency tree, progress (`done`/`total`), and `last_event_id` |
| `GET` | `/nodes/{id}` | Node detail, owner, matched commits, and latest AI judge decision |
| `POST` | `/nodes/{id}/confirm` | Manually confirm node completion; triggers atomic cascade unlock |
| `PATCH` | `/nodes/{id}/owner` | Manually assign or change node owner |

### Webhooks
| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/webhooks/github` | Ingests HMAC-SHA256 signed GitHub push, PR, and workflow events |

### Share Links & Read-Only Viewer
| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/projects/{id}/share` | Generate a 32-byte secure viewer link token |
| `DELETE` | `/projects/{id}/share` | Revoke a viewer link (`?token=<token>`) or all active links for the project |
| `GET` | `/view/{token}` | Read-only tree representation (no secrets, emails, or tokens) |

### Notifications
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/notifications` | List in-app notifications for authenticated user |
| `POST` | `/notifications/{id}/read` | Mark notification as read |
