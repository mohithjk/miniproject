# AI Project Coordinator — Backend

FastAPI backend, database migrations, and asynchronous `SKIP LOCKED` background worker for AI Project Coordinator (CodeCanopy).

For full-stack setup (including the Next.js frontend) and the complete API reference, see the root [readme.md](../readme.md).

---

## Prerequisites

- **Python 3.12+** (for local runs)
- **PostgreSQL 16** / **Neon Postgres** (or SQLite for lightweight local dev)
- **Docker & Docker Compose** (optional, for containerized runs)

---

## Environment Configuration

Create `backend/.env` before running locally:

```env
# Option A: Neon Postgres (use postgresql+asyncpg:// and ssl=require; remove sslmode/channel_binding)
DATABASE_URL=postgresql+asyncpg://<user>:<password>@<neon-host>/<db>?ssl=require

# Option B: Local PostgreSQL
# DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ai_coordinator

# Option C: Quick local SQLite
# DATABASE_URL=sqlite+aiosqlite:///./dev.db

SECRET_KEY=replace_with_a_32_plus_char_secret_key
FERNET_KEY=3DrM-CaUx0MNUkhT9A4YIqj6815bNjImM_rxdnkfa20=
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173
WEBHOOK_BASE_URL=http://localhost:8000

# GitHub OAuth (needed for live GitHub sign-in & repo sync)
GITHUB_CLIENT_ID=
GITHUB_CLIENT_SECRET=
GITHUB_REDIRECT_URI=http://localhost:8000/auth/github/callback

# Optional chat webhooks
DISCORD_WEBHOOK_URL=
SLACK_WEBHOOK_URL=
```

---

## Running Locally (Python)

1. Create and activate a virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Apply Alembic database migrations:
   ```bash
   alembic upgrade head
   ```
3. Start the API server:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```
4. *(Optional, second terminal)* Start the background worker to process queued `plan`, `match`, and `judge` jobs:
   ```bash
   source .venv/bin/activate
   python -m app.worker
   ```

- **API**: `http://localhost:8000`
- **Health**: `http://localhost:8000/health`
- **Docs**: `http://localhost:8000/docs`

---

## Running with Docker Compose

Starts PostgreSQL 16, runs `alembic upgrade head`, and starts both `api` and `worker`:

```bash
docker compose up --build
```

Stop containers:
```bash
docker compose down
```

---

## Database Migrations

- Apply all migrations:
  ```bash
  alembic upgrade head
  ```
- Create a new migration after editing `app/models.py`:
  ```bash
  alembic revision --autogenerate -m "describe_change"
  ```

---

## Testing & Linting

```bash
pytest -v
ruff check .
```
