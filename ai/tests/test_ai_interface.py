import json

import httpx
import pytest
from ai import ai_interface
from ai.config import settings


class MockResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        raw = self.content if isinstance(self.content, str) else json.dumps(self.content)
        return {"choices": [{"message": {"content": raw}}]}


class MockClient:
    content = {}
    request = None

    def __init__(self, **kwargs):
        self.timeout = kwargs["timeout"]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers, json):
        self.__class__.request = {"url": url, "headers": headers, "payload": json}
        return MockResponse(self.__class__.content)


def install_response(monkeypatch, content):
    MockClient.content = content
    MockClient.request = None
    monkeypatch.setattr("ai.ai_interface.httpx.AsyncClient", MockClient)


def valid_plan():
    return {
        "nodes": [
            {"key": "n1", "title": "Setup", "role": "backend", "depends_on": []},
            {"key": "n2", "title": "API", "role": "backend", "depends_on": ["n1"]},
            {"key": "n3", "title": "UI", "role": "frontend", "depends_on": ["n1"]},
        ]
    }


@pytest.mark.asyncio
async def test_generate_plan_uses_configured_compatible_api_and_validates_graph(monkeypatch):
    install_response(monkeypatch, valid_plan())

    result = await ai_interface.generate_plan("# Project", ["backend/app.py"])

    assert len(result["nodes"]) == 3
    assert result["nodes"][1]["depends_on"] == ["n1"]
    assert result["nodes"][1]["dependencies"] == ["n1"]
    request = MockClient.request
    assert request["url"] == f"{settings.AI_API_BASE_URL}/chat/completions"
    assert request["payload"]["model"] == settings.AI_MODEL
    assert request["payload"]["response_format"] == {"type": "json_object"}
    assert request["headers"]["Authorization"] == f"Bearer {settings.AI_API_KEY}"


@pytest.mark.asyncio
async def test_model_outputs_are_rejected_when_graph_or_match_is_invalid(monkeypatch):
    cyclic_plan = valid_plan()
    cyclic_plan["nodes"][0]["depends_on"] = ["n2"]
    install_response(monkeypatch, cyclic_plan)
    with pytest.raises(ai_interface.AIServiceError, match="cyclic dependencies"):
        await ai_interface.generate_plan("", [])

    install_response(monkeypatch, {"node_key": "unknown", "confidence": 0.9})
    with pytest.raises(ai_interface.AIServiceError, match="unknown node"):
        await ai_interface.match_commit(
            {"message": "change"},
            [{"key": "n1", "title": "Setup"}],
        )

    install_response(monkeypatch, {"verdict": "done", "confidence": 1.5, "reason": "Complete"})
    with pytest.raises(ai_interface.AIServiceError, match="invalid completion judgment"):
        await ai_interface.judge_completion({}, "", {})


@pytest.mark.asyncio
async def test_recommend_next_work_validates_candidate_node(monkeypatch):
    install_response(monkeypatch, {
        "node_key": "n2",
        "reason": "Its foundation is complete.",
        "suggested_steps": ["Implement the API route", "Add integration tests"],
    })

    result = await ai_interface.recommend_next_work(
        [{"key": "n1", "status": "done"}, {"key": "n2", "status": "ready"}],
        [],
    )

    assert result["node_key"] == "n2"
    assert len(result["suggested_steps"]) == 2


@pytest.mark.asyncio
async def test_request_json_strips_markdown_fences_and_extracts_embedded_json(monkeypatch):
    install_response(
        monkeypatch,
        '```json\n{"node_key": "n2", "reason": "Ready to start.", "suggested_steps": ["Write route"]}\n```',
    )
    fenced_result = await ai_interface.recommend_next_work(
        [{"key": "n2", "status": "ready"}],
        [],
    )
    assert fenced_result["node_key"] == "n2"

    install_response(
        monkeypatch,
        'Next recommendation:\n{"node_key": "n2", "reason": "Ready now.", "suggested_steps": ["Add test"]}\nDone.',
    )
    embedded_result = await ai_interface.recommend_next_work(
        [{"key": "n2", "status": "ready"}],
        [],
    )
    assert embedded_result["suggested_steps"] == ["Add test"]


@pytest.mark.asyncio
async def test_missing_configuration_and_transport_failures_are_explicit(monkeypatch):
    monkeypatch.setattr(settings, "AI_API_BASE_URL", "")
    with pytest.raises(ai_interface.AIServiceError, match="AI_API_BASE_URL"):
        await ai_interface.match_commit({"message": "change"}, [{"key": "n1"}])

    monkeypatch.setattr(settings, "AI_API_BASE_URL", "https://ai.test/v1")

    class FailingClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.ConnectError("provider unavailable")

    monkeypatch.setattr("ai.ai_interface.httpx.AsyncClient", FailingClient)
    with pytest.raises(ai_interface.AIServiceError, match="AI provider request failed"):
        await ai_interface.judge_completion({}, "", {})


@pytest.mark.asyncio
async def test_analyze_project_understanding_returns_validated_brief_and_roles(monkeypatch):
    install_response(
        monkeypatch,
        {
            "summary": "A car pricing estimator with ML pipeline and web UI.",
            "already_built": ["Dataset CSV", "Basic README"],
            "remaining_goals": ["Clean dataset", "Train regression model", "Build UI"],
            "suggested_roles": ["Backend", "AI/ML", "frontend", "backend"],
        },
    )

    result = await ai_interface.analyze_project_understanding(
        readme="# Car Price AI",
        file_tree=["README.md", "data/cars.csv"],
        repository_context={"default_branch": "main"},
        user_feedback="Focus on backend data prep first.",
    )

    assert result["summary"] == "A car pricing estimator with ML pipeline and web UI."
    assert result["already_built"] == ["Dataset CSV", "Basic README"]
    assert result["remaining_goals"] == ["Clean dataset", "Train regression model", "Build UI"]
    assert result["suggested_roles"] == ["backend", "ai_ml", "frontend"]
    payload_sent = MockClient.request["payload"]["messages"][1]["content"]
    assert "Focus on backend data prep first." in payload_sent


@pytest.mark.asyncio
async def test_generate_next_nodes_initial_single_and_incremental_validation(monkeypatch):
    # Initial tree generation returns only 1 starting node even if model outputs 2
    install_response(
        monkeypatch,
        {
            "nodes": [
                {
                    "key": "DATA_PREP",
                    "title": "Prepare and Clean Car Dataset",
                    "description": "Clean missing values and normalize columns.",
                    "role": "Backend",
                    "done_criteria": "Cleaned CSV saved and schema checked.",
                    "path_hints": ["data/clean.py"],
                    "depends_on_keys": [],
                },
                {
                    "key": "EXTRA_NODE",
                    "title": "Should be truncated on initial start",
                    "role": "frontend",
                    "depends_on_keys": [],
                },
            ],
            "project_complete": False,
        },
    )

    initial = await ai_interface.generate_next_nodes(
        project_understanding={"summary": "Car app"},
        completed_nodes=[],
        active_nodes=[],
        available_roles=["backend", "frontend"],
    )
    assert initial["project_complete"] is False
    assert len(initial["nodes"]) == 1
    assert initial["nodes"][0]["key"] == "DATA_PREP"
    assert initial["nodes"][0]["role"] == "backend"

    # Incremental step after DATA_PREP completes -> up to 2 next nodes
    install_response(
        monkeypatch,
        {
            "nodes": [
                {
                    "key": "MODEL_TRAIN",
                    "title": "Train Regression Model",
                    "description": "Fit and evaluate baseline model.",
                    "role": "ai_ml",
                    "done_criteria": "Model artifact saved with RMSE logged.",
                    "path_hints": ["ml/train.py"],
                    "depends_on_keys": ["DATA_PREP"],
                }
            ],
            "project_complete": False,
        },
    )
    nxt = await ai_interface.generate_next_nodes(
        project_understanding={"summary": "Car app"},
        completed_nodes=[{"key": "DATA_PREP", "title": "Prepare and Clean Car Dataset"}],
        active_nodes=[],
        available_roles=["backend", "ai_ml"],
        latest_diff="Added data/clean.py",
    )
    assert len(nxt["nodes"]) == 1
    assert nxt["nodes"][0]["depends_on_keys"] == ["DATA_PREP"]

    # Rejects unknown dependency key
    install_response(
        monkeypatch,
        {
            "nodes": [
                {
                    "key": "UI_BUILD",
                    "title": "Build UI",
                    "role": "frontend",
                    "depends_on_keys": ["NON_EXISTENT"],
                }
            ],
            "project_complete": False,
        },
    )
    with pytest.raises(ai_interface.AIServiceError, match="unknown node"):
        await ai_interface.generate_next_nodes(
            project_understanding={"summary": "Car app"},
            completed_nodes=[{"key": "DATA_PREP"}],
            active_nodes=[],
            available_roles=["frontend"],
        )

    # Allows empty nodes when project_complete=True
    install_response(monkeypatch, {"nodes": [], "project_complete": True})
    done_res = await ai_interface.generate_next_nodes(
        project_understanding={"summary": "Car app"},
        completed_nodes=[{"key": "DATA_PREP"}],
        active_nodes=[],
        available_roles=["backend"],
    )
    assert done_res == {"nodes": [], "project_complete": True}


@pytest.mark.asyncio
async def test_detect_idea_change_validates_payload(monkeypatch):
    install_response(
        monkeypatch,
        {
            "change_detected": True,
            "confidence": 0.88,
            "detected_summary": "Switched from REST API to real-time WebSocket chat.",
            "question_for_user": "Did your project pivot to a real-time WebSocket chat architecture?",
        },
    )

    result = await ai_interface.detect_idea_change(
        current_understanding={"summary": "REST API task tracker"},
        readme="# Real-time WebSocket Chat",
        recent_commits=[{"sha": "abc1234", "message": "Switch README to WebSocket chat"}],
    )
    assert result["change_detected"] is True
    assert result["confidence"] == 0.88
    assert "WebSocket" in result["detected_summary"]

    # Rejects invalid confidence > 1
    install_response(
        monkeypatch,
        {
            "change_detected": False,
            "confidence": 1.4,
            "detected_summary": "",
            "question_for_user": "",
        },
    )
    with pytest.raises(ai_interface.AIServiceError, match="invalid idea-change check"):
        await ai_interface.detect_idea_change({}, "", [])


@pytest.mark.asyncio
async def test_revise_project_understanding_and_pivot_next_node(monkeypatch):
    install_response(
        monkeypatch,
        {
            "summary": "Real-time WebSocket chat built on existing auth foundation.",
            "already_built": ["GitHub OAuth login"],
            "remaining_goals": ["Build WebSocket room server", "Update chat UI"],
            "suggested_roles": ["Backend", "frontend"],
            "pivot_title": "Pivot: WebSocket Chat",
        },
    )

    revised = await ai_interface.revise_project_understanding(
        previous_understanding={"summary": "REST API task tracker"},
        change_summary="Switch to real-time WebSocket chat",
        completed_nodes=[{"key": "n1", "title": "GitHub OAuth login"}],
        readme="# WebSocket Chat",
    )
    assert revised["pivot_title"] == "Pivot: WebSocket Chat"
    assert revised["suggested_roles"] == ["backend", "frontend"]

    install_response(
        monkeypatch,
        {
            "nodes": [
                {
                    "key": "n3",
                    "title": "Build WebSocket Room Server",
                    "description": "Add FastAPI WebSocket endpoint.",
                    "role": "backend",
                    "done_criteria": "Clients exchange messages over /ws.",
                    "path_hints": ["backend/app/ws.py"],
                    "depends_on_keys": ["pivot_2"],
                }
            ],
            "project_complete": False,
        },
    )
    next_res = await ai_interface.generate_next_nodes(
        project_understanding=revised,
        completed_nodes=[{"key": "n1"}, {"key": "pivot_2", "node_type": "pivot"}],
        active_nodes=[],
        available_roles=["backend", "frontend"],
        latest_diff="Switch to real-time WebSocket chat",
        max_nodes=1,
        anchor_node_key="pivot_2",
    )
    assert len(next_res["nodes"]) == 1
    assert next_res["nodes"][0]["depends_on_keys"] == ["pivot_2"]


@pytest.mark.asyncio
async def test_summarize_readme_and_groq_api_key_handling(monkeypatch):
    monkeypatch.setattr(settings, "AI_API_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(settings, "AI_API_KEY", "")
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")

    assert ai_interface.is_configured() is False
    with pytest.raises(ai_interface.AIServiceError, match="Groq API key is missing"):
        await ai_interface.summarize_readme("acme", "demo", "# Demo")

    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_groq_key")
    assert ai_interface.is_configured() is True

    install_response(
        monkeypatch,
        {
            "project_name": "Demo App",
            "purpose": "Coordinates team engineering workflows.",
            "problem_solved": "Eliminates manual dependency tracking.",
            "features": ["GitHub OAuth", "Live dependency tree"],
            "tech_stack": {
                "languages": ["Python", "TypeScript"],
                "frameworks": ["FastAPI", "Next.js"],
                "tools": ["Docker"],
                "databases": ["PostgreSQL"],
            },
            "work_by_role": {
                "frontend": ["Build dashboard UI"],
                "backend": ["Implement API endpoints"],
                "ai_ml": [],
                "security": [],
                "devops": [],
            },
            "uncertain_items": [],
            "confidence": "high",
            "confidence_reason": "Clear README structure and stack.",
        },
    )

    summary = await ai_interface.summarize_readme(
        repo_owner="acme",
        repo_name="demo",
        readme_text="# Demo App\nCoordinates team engineering workflows.",
        file_tree=["backend/app/main.py", "frontend/app/page.tsx"],
    )
    assert summary["project_name"] == "Demo App"
    assert summary["confidence"] == "high"
    assert MockClient.request["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert MockClient.request["headers"]["Authorization"] == "Bearer gsk_test_groq_key"
    assert MockClient.request["payload"]["model"] == "openai/gpt-oss-120b"


@pytest.mark.asyncio
async def test_generate_next_nodes_coerces_string_path_hints(monkeypatch):
    install_response(
        monkeypatch,
        {
            "nodes": [
                {
                    "key": "n2",
                    "title": "Build Chat UI",
                    "description": "Create chat components",
                    "role": "frontend",
                    "done_criteria": "Chat renders messages",
                    "path_hints": "frontend/components/ChatWindow.tsx",
                    "depends_on_keys": "n1",
                }
            ],
            "project_complete": False,
        },
    )
    res = await ai_interface.generate_next_nodes(
        project_understanding={"summary": "Chat app", "already_built": [], "remaining_goals": ["Chat UI"], "suggested_roles": ["frontend"]},
        completed_nodes=[{"key": "n1", "title": "Setup"}],
        active_nodes=[],
        available_roles=["frontend"],
    )
    assert res["nodes"][0]["path_hints"] == ["frontend/components/ChatWindow.tsx"]
    assert res["nodes"][0]["depends_on_keys"] == ["n1"]
