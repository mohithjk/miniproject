# AI package

This folder contains the model-backed AI implementation, provider settings, tests, and setup guidance. Backend job handlers call these functions; database access and application workflows remain in `backend/`.

## Capabilities

- `ai_interface.generate_plan`: creates a dependency plan and validates its schema and graph.
- `ai_interface.match_commit`: matches a commit to an open plan node.
- `ai_interface.judge_completion`: assesses completion evidence against a node's criteria.

All three use an OpenAI-compatible Chat Completions endpoint. Model output is validated before it can affect task state. Missing configuration, provider failures, and invalid responses raise explicit errors.

## Configuration

Configure these environment variables for both the backend API and worker:

- `AI_API_BASE_URL`: OpenAI-compatible endpoint. For local Ollama, use `http://localhost:11434/v1`.
- `AI_MODEL`: model identifier.
- `AI_API_KEY`: leave empty for local Ollama; use `ollama` only if a compatible client requires a non-empty key.
- `AI_TIMEOUT_SECONDS`: request timeout; the local Ollama example uses `120` seconds.

The checked-in local example uses `qwen2.5:7b`. Confirm it is installed with `ollama list`; if you
choose another local model, set `AI_MODEL` to its exact Ollama model name. Copy these values into
`backend/.env` for both the API and worker.

Copy the values from `.env.example` into `backend/.env`, alongside the backend's own settings. The backend `.env.example` contains only backend settings. Never commit real credentials.

## Tests

From `backend/`, run the AI unit tests with `python -m pytest ../ai/tests -q`. The full backend test command `python -m pytest -q` also discovers this folder.
