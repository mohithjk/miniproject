import json as json_module

import pytest

from ai.config import settings


@pytest.fixture(autouse=True)
def mock_ai_provider(monkeypatch):
    """Keep application tests offline while exercising the AI request path."""
    plan = {
        "nodes": [
            {
                "key": "n1",
                "title": "Project Setup & Base Architecture",
                "description": "Initialize repository structure, Docker environment, and base configuration.",
                "role": "backend",
                "done_criteria": "FastAPI skeleton running with DB models and health check.",
                "path_hints": ["backend/app", "docker-compose.yml"],
                "depends_on": [],
            },
            {
                "key": "n2",
                "title": "Authentication & GitHub Integration",
                "description": "Implement OAuth flow and encrypted GitHub token storage.",
                "role": "security",
                "done_criteria": "GitHub OAuth callback and member auth verified.",
                "path_hints": ["backend/app/auth.py"],
                "depends_on": ["n1"],
            },
            {
                "key": "n3",
                "title": "Interactive Tree UI",
                "description": "Frontend visualization of nodes and dependency edges.",
                "role": "frontend",
                "done_criteria": "Tree dashboard renders nodes with status-based colors.",
                "path_hints": ["frontend/src"],
                "depends_on": ["n1"],
            },
        ]
    }

    class MockResponse:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": json_module.dumps(self.content)}}]}

    class MockAIClient:
        def __init__(self, **kwargs):
            self.timeout = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers, json):
            system_prompt = json["messages"][0]["content"]
            user_payload = json_module.loads(json["messages"][1]["content"])
            if system_prompt.startswith("Create a useful project implementation plan") or system_prompt.startswith("Create a practical implementation plan"):
                result = plan
            elif system_prompt.startswith("Analyze the repository evidence"):
                feedback = (user_payload.get("user_feedback") or "").strip()
                result = {
                    "summary": (
                        f"Repository plan refined with feedback: {feedback}"
                        if feedback
                        else "Full-stack project ready for incremental execution."
                    ),
                    "already_built": ["Initial repository structure"],
                    "remaining_goals": ["Implement core features", "Verify integration and tests"],
                    "suggested_roles": ["backend", "frontend"],
                }
            elif system_prompt.startswith("Generate ONLY the single starting node"):
                result = {
                    "nodes": [
                        {
                            "key": "n1",
                            "title": "Project Setup & Foundation",
                            "description": "Prepare core project configuration and base module structure.",
                            "role": "backend",
                            "done_criteria": "Core backend structure runs cleanly.",
                            "path_hints": ["backend/app"],
                            "depends_on_keys": [],
                        }
                    ],
                    "project_complete": False,
                }
            elif system_prompt.startswith("Based on the confirmed project_understanding"):
                existing = set(user_payload.get("existing_keys") or [])
                completed = user_payload.get("completed_nodes") or []
                last_key = completed[-1]["key"] if completed else "n1"
                next_idx = len(existing) + 1
                if next_idx > 3:
                    result = {"nodes": [], "project_complete": True}
                else:
                    result = {
                        "nodes": [
                            {
                                "key": f"n{next_idx}",
                                "title": f"Incremental Step {next_idx}",
                                "description": f"Follow-up task unlocked after {last_key}.",
                                "role": "frontend" if next_idx % 2 == 0 else "backend",
                                "done_criteria": f"Step {next_idx} verified.",
                                "path_hints": ["frontend" if next_idx % 2 == 0 else "backend"],
                                "depends_on_keys": [last_key],
                            }
                        ],
                        "project_complete": False,
                    }
            elif system_prompt.startswith("Match the commit"):
                candidates = user_payload["candidate_nodes"]
                result = {
                    "node_key": candidates[0]["key"] if candidates else None,
                    "confidence": 0.85,
                }
            else:
                result = {"verdict": "done", "confidence": 0.9, "reason": "Test assessment."}
            return MockResponse(result)

    monkeypatch.setattr(settings, "AI_API_BASE_URL", "https://ai.test/v1")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "test-model")
    monkeypatch.setattr("ai.ai_interface.httpx.AsyncClient", MockAIClient)
