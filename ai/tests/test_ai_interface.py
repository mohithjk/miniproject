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
        return {"choices": [{"message": {"content": json.dumps(self.content)}}]}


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
