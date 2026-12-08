"""README- and summary-driven project planning and commit evaluation helpers."""
import re
from typing import Any, Optional


def _infer_path_hints(
    role: str,
    keywords: tuple[str, ...],
    file_tree: list[str],
    tech_stack: dict[str, list[str]],
) -> list[str]:
    """Select realistic file/directory hints from repository tree or detected stack."""
    if file_tree:
        matches: list[str] = []
        for path in file_tree:
            lowered = path.lower()
            if any(kw in lowered for kw in keywords) and path not in matches:
                matches.append(path)
            if len(matches) >= 3:
                return matches

    languages = set(tech_stack.get("languages", []))
    frameworks = set(tech_stack.get("frameworks", []))
    databases = set(tech_stack.get("databases", []))
    tools = set(tech_stack.get("tools", []))

    is_node_js = "Node.js" in frameworks or "Express.js" in frameworks or "JavaScript" in languages
    is_next_react = "Next.js" in frameworks or "React" in frameworks
    is_python = "Python" in languages or any(f in frameworks for f in ("FastAPI", "Django", "Flask"))

    if role == "frontend":
        if is_next_react:
            return ["src/components/", "src/pages/"]
        if "HTML" in languages or "CSS" in languages or is_node_js:
            return ["public/", "public/css/", "public/js/"]
        return ["src/ui/", "assets/"]

    if role == "security":
        if is_node_js:
            return ["src/routes/auth.js", "src/middleware/auth.js"]
        if is_python:
            return ["app/auth.py", "tests/test_auth.py"]
        return ["src/auth/"]

    if role == "devops":
        hints: list[str] = ["tests/"]
        if "GitHub Actions" in tools:
            hints.append(".github/workflows/")
        if "Docker" in tools:
            hints.append("Dockerfile")
        if is_node_js and "package.json" not in hints:
            hints.append("package.json")
        return hints[:3]

    if role == "ai_ml":
        return ["src/ai/", "tests/test_ai/"]

    # Backend / database default
    if any(kw in ("database", "schema", "mysql", "postgres", "sqlite", "mongodb") for kw in keywords) and databases:
        return ["db/schema.sql", "src/models/"] if is_node_js else ["src/models/", "migrations/"]
    if is_node_js:
        return ["src/routes/", "src/controllers/", "src/models/"]
    if is_python:
        return ["app/", "tests/"]
    return ["src/", "app/", "backend/app"]


def _clean_feature_title(feature_text: str) -> str:
    """Shorten a feature bullet into a crisp task title."""
    cleaned = re.sub(r"\s+", " ", feature_text).strip().rstrip(".")
    if len(cleaned) <= 68:
        return cleaned[:1].upper() + cleaned[1:]
    truncated = cleaned[:65].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{truncated}..."


def _classify_feature(feature_text: str) -> tuple[str, str]:
    """Classify a feature description into (category, role)."""
    lowered = feature_text.lower()

    if re.search(r"\b(ai|ml|machine learning|llm|recommend|predict|neural|nlp|embedding|rag|chatbot)\b", lowered):
        return "ai", "ai_ml"

    if re.search(
        r"\b(register|registration|sign\s*up|signin|sign\s*in|login|log\s*in|auth|authentication|password|session|jwt|oauth|rbac|permission|access\s+control)\b",
        lowered,
    ):
        return "auth", "security"

    if re.search(
        r"\b(dashboard|visualiz|chart|graph|ui|interface|view\s+task|frontend|page|screen|layout|calendar\s+view)\b",
        lowered,
    ):
        return "ui", "frontend"

    if re.search(r"\b(reminder|remind|notif|notification|alert|email\s+alert|upcoming)\b", lowered):
        return "notification", "backend"

    if re.search(r"\b(create|edit|update|delete|crud|manage)\b", lowered):
        return "domain_crud", "backend"

    if re.search(
        r"\b(priorit|deadline|due\s*date|categor|subject|tag|track|status|pending|completed|filter|search|progress|report)\b",
        lowered,
    ):
        return "domain_feature", "backend"

    return "domain_feature", "backend"


def _feature_done_criteria(feature_text: str, role: str, tech_stack: dict[str, list[str]]) -> str:
    """Create concrete, stack-accurate acceptance criteria for a feature node."""
    clean = feature_text.strip().rstrip(".")
    databases = tech_stack.get("databases", [])
    db_phrase = f" persisted in {', '.join(databases[:2])}" if databases else ""

    if role == "security":
        return f"{clean} works end-to-end with input validation, credential protection, and protected routes."
    if role == "frontend":
        fe = [t for t in (*tech_stack.get("languages", []), *tech_stack.get("frameworks", [])) if t in ("HTML", "CSS", "JavaScript", "TypeScript", "React", "Next.js", "Vue.js", "Angular", "Tailwind CSS", "Bootstrap")]
        fe_note = f" built with {', '.join(fe[:3])}" if fe else ""
        return f"{clean} renders responsive views{fe_note} connected to live application data."
    if role == "ai_ml":
        return f"{clean} runs reliably with validated inputs and outputs."
    if role == "devops":
        return f"{clean} verified with automated checks and clean repository configuration."
    return f"{clean} implemented with validated endpoints{db_phrase} and error handling."


def generate_plan(
    readme: str,
    file_tree: list[str],
    summary: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Generate a dependency-ordered task plan from the repository's README and confirmed summary."""
    from app.services.summary import analyze_readme

    readme_text = (readme or "").strip()
    if summary is None:
        summary_data = analyze_readme(
            repo_owner="repository",
            repo_name="project",
            readme_text=readme_text,
            file_tree=file_tree,
        )
    else:
        summary_data = summary

    project_name = (summary_data.get("project_name") or "Project").strip()
    features: list[str] = [str(f).strip() for f in (summary_data.get("features") or []) if str(f).strip()]
    tech_stack: dict[str, list[str]] = {
        "languages": list(summary_data.get("tech_stack", {}).get("languages") or []),
        "frameworks": list(summary_data.get("tech_stack", {}).get("frameworks") or []),
        "tools": list(summary_data.get("tech_stack", {}).get("tools") or []),
        "databases": list(summary_data.get("tech_stack", {}).get("databases") or []),
    }
    work_by_role: dict[str, list[str]] = summary_data.get("work_by_role") or {}

    languages = tech_stack["languages"]
    frameworks = tech_stack["frameworks"]
    databases = tech_stack["databases"]
    tools = tech_stack["tools"]

    has_frontend = bool(work_by_role.get("frontend")) or any(
        t in (*languages, *frameworks)
        for t in ("HTML", "CSS", "JavaScript", "TypeScript", "React", "Next.js", "Vue.js", "Angular", "Tailwind CSS", "Bootstrap")
    ) or any("frontend" in p.lower() or "public" in p.lower() for p in file_tree)
    has_security = bool(work_by_role.get("security")) or bool(
        re.search(r"\b(auth|login|register|registration|oauth|jwt|password|security)\b", readme_text, re.IGNORECASE)
    )
    has_devops = bool(work_by_role.get("devops")) or any(
        t in tools for t in ("Docker", "GitHub Actions", "Pytest", "Jest", "ESLint", "Git", "GitHub")
    ) or bool(re.search(r"\b(test|testing|ci|cd|deploy|devops)\b", readme_text, re.IGNORECASE))

    nodes: list[dict[str, Any]] = []

    def add_node(
        *,
        title: str,
        description: str,
        role: str,
        done_criteria: str,
        path_keywords: tuple[str, ...],
        depends_on: list[str],
    ) -> str:
        key = f"n{len(nodes) + 1}"
        deps = list(dict.fromkeys(d for d in depends_on if d != key))
        nodes.append(
            {
                "key": key,
                "title": title,
                "description": description,
                "role": role,
                "done_criteria": done_criteria,
                "path_hints": _infer_path_hints(role, path_keywords, file_tree, tech_stack),
                "depends_on": deps,
                "dependencies": list(deps),
            }
        )
        return key

    # Minimal / empty README without explicit features: return 3 repository-neutral foundational tasks
    if len(features) < 2:
        stack_desc = ", ".join([*frameworks[:2], *languages[:2], *databases[:1]])
        stack_phrase = f" using {stack_desc}" if stack_desc else ""
        root_role = "frontend" if has_frontend and not frameworks and not databases and "Python" not in languages else "backend"

        n1 = add_node(
            title=f"{project_name} Setup & Core Structure",
            description=f"Initialize project structure, configuration, and entry points for {project_name}{stack_phrase}.",
            role=root_role,
            done_criteria=f"Base project layout and entry point run cleanly{stack_phrase}.",
            path_keywords=("app", "src", "server", "main", "index"),
            depends_on=[],
        )

        second_role = "security" if has_security else "backend"
        if second_role == "security":
            second_title = "Authentication & Core Data Layer"
            second_desc = f"Implement user access controls and core data models for {project_name}."
            second_done = "Authentication checks and primary data persistence verified."
        else:
            second_title = "Core Application Logic & Data Persistence"
            second_desc = f"Implement the core workflows and storage layer for {project_name}."
            second_done = "Core workflows run with validated inputs and persistence."

        add_node(
            title=second_title,
            description=second_desc,
            role=second_role,
            done_criteria=second_done,
            path_keywords=("auth", "model", "db", "route", "api"),
            depends_on=[n1],
        )

        third_role = "frontend" if has_frontend else "devops"
        if third_role == "frontend":
            third_title = "User Interface & End-to-End Flow"
            third_desc = f"Build user-facing views and connect them to {project_name} workflows."
            third_done = "Primary user views render cleanly and connect to application data."
        else:
            third_title = "Verification & Test Suite"
            third_desc = f"Add automated checks and verify core behaviors for {project_name}."
            third_done = "Automated tests pass for the implemented modules."

        add_node(
            title=third_title,
            description=third_desc,
            role=third_role,
            done_criteria=third_done,
            path_keywords=("ui", "public", "frontend", "test"),
            depends_on=[n1],
        )
        return {"nodes": nodes}

    # Feature-rich README: build structured setup -> DB -> auth -> core domain -> UI/reminders -> testing
    be_stack = [t for t in (*frameworks, *languages) if t in ("Node.js", "Express.js", "FastAPI", "Django", "Flask", "Spring Boot", "Python", "JavaScript", "TypeScript", "Go", "Rust", "Java", "PHP", "C#", "Ruby")]
    be_label = ", ".join(be_stack[:2]) if be_stack else "application"

    setup_key = add_node(
        title=f"Project Setup & {be_label} Foundation",
        description=f"Initialize {project_name} folder structure, dependencies, and base {be_label} server configuration.",
        role="backend" if (be_stack or not has_frontend) else "frontend",
        done_criteria=f"Base {be_label} server starts cleanly with organized project routes and static assets.",
        path_keywords=("server", "app", "index", "main", "package"),
        depends_on=[],
    )

    foundation_key = setup_key
    if databases:
        db_names = ", ".join(databases[:2])
        foundation_key = add_node(
            title=f"{db_names} Database Schema & Connection",
            description=f"Design relational/data schemas and database connectivity for {project_name} using {db_names}.",
            role="backend",
            done_criteria=f"{db_names} connection established and tables/collections initialized for core project entities.",
            path_keywords=("db", "schema", "model", "migration", "database"),
            depends_on=[setup_key],
        )

    # Sort classified features by architectural layer so dependencies flow cleanly without cycles
    classified: list[tuple[str, str, str]] = []
    for feat in features[:30]:
        category, role = _classify_feature(feat)
        classified.append((feat, category, role))

    auth_nodes: list[str] = []
    crud_nodes: list[str] = []
    domain_nodes: list[str] = []
    ai_nodes: list[str] = []
    ui_nodes: list[str] = []
    notification_nodes: list[str] = []

    # Layer 1: Auth / Security
    for feat, category, role in classified:
        if category == "auth":
            k = add_node(
                title=_clean_feature_title(feat),
                description=f"Implement {feat.strip().rstrip('.')} with secure credential handling and access control.",
                role=role,
                done_criteria=_feature_done_criteria(feat, role, tech_stack),
                path_keywords=("auth", "login", "user", "session"),
                depends_on=[foundation_key],
            )
            auth_nodes.append(k)

    domain_base_deps = [*(auth_nodes[:1] or [foundation_key])]
    if foundation_key not in domain_base_deps and foundation_key != setup_key:
        domain_base_deps.insert(0, foundation_key)

    # Layer 2: Core CRUD operations
    for feat, category, role in classified:
        if category == "domain_crud":
            k = add_node(
                title=_clean_feature_title(feat),
                description=f"Build backend endpoints and validation to support: {feat.strip().rstrip('.')}.",
                role=role,
                done_criteria=_feature_done_criteria(feat, role, tech_stack),
                path_keywords=("task", "route", "controller", "api", "crud"),
                depends_on=list(domain_base_deps),
            )
            crud_nodes.append(k)

    # Layer 3: Domain logic (priorities, deadlines, categories, tracking) & AI
    feature_parent_deps = crud_nodes[:2] if crud_nodes else list(domain_base_deps)
    for feat, category, role in classified:
        if category == "domain_feature":
            k = add_node(
                title=_clean_feature_title(feat),
                description=f"Implement domain workflows and persistence for: {feat.strip().rstrip('.')}.",
                role=role,
                done_criteria=_feature_done_criteria(feat, role, tech_stack),
                path_keywords=("task", "subject", "category", "priority", "track", "api"),
                depends_on=list(feature_parent_deps),
            )
            domain_nodes.append(k)
        elif category == "ai":
            k = add_node(
                title=_clean_feature_title(feat),
                description=f"Implement AI/ML module for: {feat.strip().rstrip('.')}.",
                role=role,
                done_criteria=_feature_done_criteria(feat, role, tech_stack),
                path_keywords=("ai", "ml", "model"),
                depends_on=list(feature_parent_deps),
            )
            ai_nodes.append(k)

    # Layer 4: Deadline reminders / notifications (prefer deadline/priority/tracking nodes when present)
    all_domain_or_crud = [*crud_nodes, *domain_nodes]
    preferred_reminder_deps = [
        key
        for key, (feat_text, cat, _) in zip(domain_nodes, [c for c in classified if c[1] == "domain_feature"])
        if re.search(r"\b(deadlines?|due|priorit\w*|track\w*|status|pending)\b", feat_text, re.IGNORECASE)
    ]
    reminder_deps = preferred_reminder_deps[:2] or [d for d in domain_nodes[-2:] if d] or feature_parent_deps
    for feat, category, role in classified:
        if category == "notification":
            k = add_node(
                title=_clean_feature_title(feat),
                description=f"Build scheduling and alert logic for: {feat.strip().rstrip('.')}.",
                role=role,
                done_criteria=_feature_done_criteria(feat, role, tech_stack),
                path_keywords=("reminder", "notif", "schedule", "alert"),
                depends_on=list(reminder_deps),
            )
            notification_nodes.append(k)

    # Layer 5: Frontend UI / Dashboard visualization
    ui_deps = list(dict.fromkeys([*(auth_nodes[:1]), *(crud_nodes[:1]), *(domain_nodes[:3]), *(ai_nodes[:1])])) or [foundation_key]
    for feat, category, role in classified:
        if category == "ui":
            k = add_node(
                title=_clean_feature_title(feat),
                description=f"Build interactive user interface and visualization for: {feat.strip().rstrip('.')}.",
                role=role,
                done_criteria=_feature_done_criteria(feat, role, tech_stack),
                path_keywords=("dashboard", "public", "view", "ui", "frontend"),
                depends_on=ui_deps,
            )
            ui_nodes.append(k)

    if has_frontend and not ui_nodes and len(nodes) < 39:
        k = add_node(
            title=f"{project_name} User Interface Views",
            description=f"Create responsive frontend screens and client interactions for {project_name}.",
            role="frontend",
            done_criteria=_feature_done_criteria("Interactive frontend views", "frontend", tech_stack),
            path_keywords=("public", "view", "frontend", "ui"),
            depends_on=ui_deps,
        )
        ui_nodes.append(k)

    # Layer 6: Verification / Testing & DevOps (only when supported by README/stack)
    if (has_devops or len(nodes) < 3) and len(nodes) < 40:
        leaf_deps = [*(ui_nodes[-1:]), *(notification_nodes[-1:])]
        if not leaf_deps:
            leaf_deps = [*(all_domain_or_crud[-2:]), *(auth_nodes[-1:])]
        if not leaf_deps:
            leaf_deps = [foundation_key]
        leaf_deps = list(dict.fromkeys(leaf_deps))

        ops_tools = [t for t in tools if t in ("Docker", "GitHub Actions", "Pytest", "Jest", "ESLint", "Git", "GitHub")]
        ops_note = f" using {', '.join(ops_tools[:3])}" if ops_tools else ""
        add_node(
            title="Integration Testing & Project Delivery",
            description=f"Write integration tests covering key user flows and verify deployment/version-control setup{ops_note}.",
            role="devops",
            done_criteria=f"End-to-end feature tests pass and repository workflow is verified{ops_note}.",
            path_keywords=("test", "spec", "workflow", "ci"),
            depends_on=leaf_deps,
        )

    return {"nodes": nodes[:40]}


def match_commit(commit: dict[str, Any], open_nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Stub function matching a commit to a candidate open node."""
    if not open_nodes:
        return {"node_key": None, "confidence": 0.0, "method": "llm"}
    return {
        "node_key": open_nodes[0].get("key"),
        "confidence": 0.85,
        "method": "llm",
    }


def judge_completion(
    node: dict[str, Any],
    diff_summary: str,
    signals: dict[str, Any],
) -> dict[str, Any]:
    """Stub function judging if a node's completion criteria have been satisfied."""
    return {
        "verdict": "done",
        "confidence": 0.9,
        "reason": "Stub assessment: Changes satisfy all done criteria.",
    }
