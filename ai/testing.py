import json as json_module
import re

import httpx
import pytest

from ai.config import settings


def _plan_from_summary(summary: dict, file_tree: list[str]) -> dict:
    """Build a realistic offline plan from a confirmed README summary for tests."""
    project_name = (summary.get("project_name") or "Project").strip()
    features = [str(f).strip() for f in (summary.get("features") or []) if str(f).strip()]
    tech_stack = summary.get("tech_stack") or {}
    databases = list(tech_stack.get("databases") or [])
    frameworks = list(tech_stack.get("frameworks") or [])
    languages = list(tech_stack.get("languages") or [])
    tools = list(tech_stack.get("tools") or [])

    nodes: list[dict] = []

    def add(title: str, desc: str, role: str, done: str, hints: list[str], deps: list[str]) -> str:
        key = f"n{len(nodes) + 1}"
        nodes.append(
            {
                "key": key,
                "title": title,
                "description": desc,
                "role": role,
                "done_criteria": done,
                "path_hints": hints or ["src/"],
                "depends_on": list(dict.fromkeys(deps)),
            }
        )
        return key

    be_label = ", ".join([*frameworks[:2], *languages[:2]]) or "application"
    n1 = add(
        f"Project Setup & {be_label} Foundation",
        f"Initialize {project_name} project structure and {be_label} server.",
        "backend",
        f"Base {be_label} server starts cleanly.",
        file_tree[:2] or ["server.js", "package.json"],
        [],
    )
    base_dep = n1
    if databases:
        db_label = ", ".join(databases[:2])
        base_dep = add(
            f"{db_label} Database Schema & Connection",
            f"Create {db_label} schema and connection layer for {project_name}.",
            "backend",
            f"{db_label} connection and tables verified.",
            ["db/schema.sql", "src/models/"],
            [n1],
        )

    auth_keys: list[str] = []
    crud_keys: list[str] = []
    domain_keys: list[str] = []
    ui_keys: list[str] = []
    reminder_keys: list[str] = []

    for feat in features[:25]:
        low = feat.lower()
        clean = feat.rstrip(".")
        if re.search(r"\b(auth|login|register|registration|password|session)\b", low):
            auth_keys.append(
                add(clean, f"Implement {clean}.", "security", f"{clean} verified.", ["src/auth/"], [base_dep])
            )
        elif re.search(r"\b(dashboard|visualiz|ui|interface|view)\b", low):
            ui_keys.append(
                add(clean, f"Build {clean}.", "frontend", f"{clean} renders live data.", ["public/"], auth_keys[:1] or [base_dep])
            )
        elif re.search(r"\b(reminder|notif|alert)\b", low):
            reminder_keys.append(
                add(clean, f"Build {clean}.", "backend", f"{clean} triggers on schedule.", ["src/reminders/"], domain_keys[:1] or crud_keys[:1] or [base_dep])
            )
        elif re.search(r"\b(create|edit|delete|crud)\b", low):
            crud_keys.append(
                add(clean, f"Implement {clean}.", "backend", f"{clean} endpoints work.", ["src/routes/"], auth_keys[:1] or [base_dep])
            )
        else:
            domain_keys.append(
                add(clean, f"Implement {clean}.", "backend", f"{clean} persisted.", ["src/routes/"], crud_keys[:1] or [base_dep])
            )

    leaf_deps = ui_keys[-1:] or reminder_keys[-1:] or domain_keys[-1:] or [base_dep]
    ops_note = f" using {', '.join(tools[:3])}" if tools else ""
    add(
        "Integration Testing & Delivery",
        f"Verify end-to-end flows for {project_name}{ops_note}.",
        "devops",
        "End-to-end tests pass.",
        ["tests/"],
        leaf_deps,
    )
    return {"nodes": nodes[:40]}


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

        async def get(self, url, *args, **kwargs):
            raise httpx.ConnectError(f"Offline test client blocked GET {url}")

        async def post(self, url, headers, json):
            system_prompt = json["messages"][0]["content"]
            user_payload = json_module.loads(json["messages"][1]["content"])
            if system_prompt.startswith("Create a useful project implementation plan") or system_prompt.startswith("Create a practical implementation plan"):
                summary = user_payload.get("summary")
                if isinstance(summary, dict) and len(summary.get("features") or []) >= 2:
                    result = _plan_from_summary(summary, user_payload.get("file_tree") or [])
                else:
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
            elif system_prompt.startswith("The team just confirmed a project pivot at node"):
                anchor = user_payload.get("anchor_node_key") or "pivot_1"
                existing = set(user_payload.get("existing_keys") or [])
                next_idx = len(existing) + 1
                result = {
                    "nodes": [
                        {
                            "key": f"n{next_idx}",
                            "title": "Implement Pivoted Architecture",
                            "description": "Start building the updated direction after the pivot checkpoint.",
                            "role": "backend",
                            "done_criteria": "New pivoted foundation runs cleanly.",
                            "path_hints": ["backend/app"],
                            "depends_on_keys": [anchor],
                        }
                    ],
                    "project_complete": False,
                }
            elif system_prompt.startswith("Compare the confirmed current_understanding"):
                readme_text = (user_payload.get("readme") or "").lower()
                shifted = "pivot" in readme_text or "change" in readme_text or "shift" in readme_text
                result = {
                    "change_detected": shifted,
                    "confidence": 0.9 if shifted else 0.15,
                    "detected_summary": (
                        "Project README indicates a shift in product direction."
                        if shifted
                        else ""
                    ),
                    "question_for_user": (
                        "Did the project direction change based on the latest README updates?"
                        if shifted
                        else ""
                    ),
                }
            elif system_prompt.startswith("The team confirmed a project direction update"):
                change_summary = user_payload.get("change_summary") or "Updated project direction"
                completed = user_payload.get("completed_nodes") or []
                result = {
                    "summary": f"Updated direction: {change_summary}",
                    "already_built": [c.get("title", "") for c in completed if c.get("title")],
                    "remaining_goals": [f"Execute: {change_summary}"],
                    "suggested_roles": ["backend", "frontend"],
                    "pivot_title": "Idea Updated",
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
            elif system_prompt.startswith("Summarize the repository README"):
                from app.services.summary import analyze_readme

                analyzed = analyze_readme(
                    repo_owner=user_payload.get("repo_owner") or "owner",
                    repo_name=user_payload.get("repo_name") or "repo",
                    readme_text=user_payload.get("readme") or "",
                    file_tree=user_payload.get("file_tree") or [],
                    notes=user_payload.get("notes") or None,
                    previous_answers=user_payload.get("previous_answers") or {},
                )
                result = {
                    "project_name": analyzed["project_name"],
                    "purpose": analyzed["purpose"],
                    "problem_solved": analyzed["problem_solved"],
                    "features": analyzed["features"],
                    "tech_stack": analyzed["tech_stack"],
                    "work_by_role": analyzed["work_by_role"],
                    "uncertain_items": analyzed["uncertain_items"],
                    "confidence": analyzed["confidence"],
                    "confidence_reason": analyzed["confidence_reason"],
                }
            elif system_prompt.startswith("You are a strict senior code reviewer"):
                commits = user_payload.get("commits") or []
                diffs = user_payload.get("code_diffs") or []
                has_code = bool(commits or diffs)
                result = {
                    "passed": has_code,
                    "verdict": "done" if has_code else "not_done",
                    "confidence": 0.9 if has_code else 0.2,
                    "summary": (
                        "Pushed commits and code diff satisfy the task done criteria."
                        if has_code
                        else "No pushed commits found yet for this task."
                    ),
                    "checks": [
                        {
                            "name": "Pushed commits detected",
                            "status": "pass" if has_code else "fail",
                            "detail": f"Found {len(commits)} commit(s) and {len(diffs)} file diff(s)."
                            if has_code
                            else "Push your implementation to GitHub first.",
                        },
                        {
                            "name": "Done criteria verification",
                            "status": "pass" if has_code else "fail",
                            "detail": "Diff aligns with task requirements." if has_code else "Implementation missing.",
                        },
                    ],
                    "missing_items": [] if has_code else ["Push code implementing this task to GitHub."],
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
