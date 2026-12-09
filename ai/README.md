# AI package

This folder contains the model-backed AI implementation, provider settings, tests, and setup guidance. Backend job handlers and routers call these functions; database access and application workflows remain in `backend/`.

## Capabilities

- `ai_interface.analyze_project_understanding`: summarizes repository evidence and suggests roles.
- `ai_interface.generate_plan` / `ai_interface.generate_next_nodes`: creates validated dependency plans and incremental next task nodes.
- `ai_interface.match_commit`: matches a commit to an open plan node.
- `ai_interface.judge_completion`: assesses completion evidence against a node's criteria.
- `ai_interface.detect_idea_change` / `ai_interface.revise_project_understanding`: detects and handles project pivots.

All operations use an OpenAI-compatible Chat Completions endpoint (configured by default for **Groq API**). Model output is validated before it can affect task state. Missing configuration, provider failures, and invalid responses raise explicit errors.

## Configuration (Groq API)

Configure these environment variables in `backend/.env` for both the backend API and worker:

- `AI_API_BASE_URL`: `https://api.groq.com/openai/v1` (or any OpenAI-compatible endpoint).
- `AI_API_KEY` (or `GROQ_API_KEY`): your Groq API key from https://console.groq.com/keys.
- `AI_MODEL`: Groq model identifier, e.g. `openai/gpt-oss-120b` (or `openai/gpt-oss-20b`).
- `AI_TIMEOUT_SECONDS`: request timeout in seconds (default `60`).

Copy the values from `.env.example` into `backend/.env` alongside the backend's own settings. Never commit real credentials.

## Tests

From `backend/`, run the AI unit tests with `python -m pytest ../ai/tests -q`. The full backend test command `python -m pytest -q` also discovers this folder.
