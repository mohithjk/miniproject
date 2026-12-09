"""README parsing and structured project summary generation service."""
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project, ProjectSummary

logger = logging.getLogger(__name__)

MAX_README_CHARS = 16000

MISSING_PROBLEM_MESSAGE = (
    "Not specified in the README. No problem statement or motivation section was found."
)
MISSING_PURPOSE_MESSAGE = (
    "Not specified in the README. Add an Overview or Purpose section to describe what this project does."
)

_LANGUAGE_PATTERNS: list[tuple[str, str]] = [
    ("HTML", r"\bhtml5?\b"),
    ("CSS", r"\bcss3?\b|\bscss\b|\bsass\b"),
    ("TypeScript", r"\btypescript\b|\.tsx?\b"),
    ("JavaScript", r"\bjavascript\b|\.jsx?\b|\bnode\.?js\b"),
    ("Python", r"\bpython\b|\.py\b|\bfastapi\b|\bdjango\b|\bflask\b|\bpytest\b"),
    ("Go", r"\bgolang\b|\bgo\.mod\b"),
    ("Rust", r"\brust\b|\bcargo\.toml\b"),
    ("Java", r"\bjava\b|\bspring\s*boot\b|\bmaven\b|\bgradle\b"),
    ("PHP", r"\bphp\b|\blaravel\b"),
    ("C#", r"\bc#\b|\bdotnet\b|\.net\b"),
    ("C++", r"\bc\+\+\b"),
    ("Ruby", r"\bruby\b|\brails\b"),
    ("SQL", r"\bsql\b"),
]

_FRAMEWORK_PATTERNS: list[tuple[str, str]] = [
    ("Next.js", r"\bnext\.?js\b"),
    ("React", r"\breact\b"),
    ("Vue.js", r"\bvue(?:\.js)?\b"),
    ("Angular", r"\bangular\b"),
    ("Node.js", r"\bnode\.?js\b"),
    ("Express.js", r"\bexpress(?:\.js)?\b"),
    ("FastAPI", r"\bfastapi\b"),
    ("Django", r"\bdjango\b"),
    ("Flask", r"\bflask\b"),
    ("Spring Boot", r"\bspring\s*boot\b"),
    ("Tailwind CSS", r"\btailwind\b"),
    ("Bootstrap", r"\bbootstrap\b"),
    ("SQLAlchemy", r"\bsqlalchemy\b"),
    ("Alembic", r"\balembic\b"),
    ("Pydantic", r"\bpydantic\b"),
]

_TOOL_PATTERNS: list[tuple[str, str]] = [
    ("Docker", r"\bdocker\b|dockerfile|docker-compose"),
    ("Visual Studio Code", r"\bvisual\s+studio\s+code\b|\bvs\s*code\b"),
    ("Git", r"(?<![a-z0-9])\bgit\b(?!hub|lab)"),
    ("GitHub", r"\bgithub\b"),
    ("GitHub Actions", r"github\s+actions|\.github/workflows"),
    ("GitHub OAuth", r"github\s+oauth|\boauth\b"),
    ("Pytest", r"\bpytest\b"),
    ("Jest", r"\bjest\b"),
    ("ESLint", r"\beslint\b"),
    ("Postman", r"\bpostman\b"),
]

_DATABASE_PATTERNS: list[tuple[str, str]] = [
    ("MySQL", r"\bmysql\b"),
    ("PostgreSQL", r"\bpostgres(?:ql)?\b"),
    ("SQLite", r"\bsqlite\b"),
    ("MongoDB", r"\bmongodb\b"),
    ("Redis", r"\bredis\b"),
]

_INLINE_SECTION_LABELS = {
    "overview",
    "purpose",
    "project overview",
    "about",
    "summary",
    "introduction",
    "description",
    "problem",
    "problem statement",
    "motivation",
    "background",
    "challenge",
    "features",
    "key features",
    "core features",
    "capabilities",
    "highlights",
    "technology stack",
    "tech stack",
    "technologies",
    "tools and technologies",
    "team roles",
    "roles",
    "roles and responsibilities",
    "team roles and responsibilities",
    "responsibilities",
}

_NON_FEATURE_SECTIONS = (
    "tech",
    "stack",
    "role",
    "responsibilit",
    "install",
    "setup",
    "usage",
    "license",
    "contribut",
    "author",
    "contact",
    "acknowledg",
    "dependenc",
    "environment",
    "prerequisite",
    "getting started",
)


def _strip_markdown(text: str) -> str:
    """Convert markdown snippets to clean plain text."""
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"[*_~]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _clean_title(raw_title: str) -> str:
    cleaned = _strip_markdown(raw_title).strip()
    cleaned = re.sub(r"^(?:project(?:\s+name)?|title)\s*:\s*", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def _detect_matches(corpus: str, patterns: list[tuple[str, str]]) -> list[str]:
    found: list[str] = []
    for label, pattern in patterns:
        if re.search(pattern, corpus, re.IGNORECASE) and label not in found:
            found.append(label)
    return found


def _is_instruction_note(notes: str) -> bool:
    """Return True when notes are only a meta-instruction asking to re-read/refresh the README."""
    cleaned = _strip_markdown(notes).lower().strip()
    if not cleaned:
        return True
    if "\n" in notes.strip():
        return False

    instruction_patterns = (
        r"^(?:please\s+)?(?:re-?read|reread|refresh|reload|fetch|re-?analyze|reanalyze|re-?generate|regenerate|update|check|review|look\s+at)\b.*\b(?:readme|summary|repo|repository|changes|again|carefully)\b[.!]*$",
        r"^(?:please\s+)?(?:re-?read|reread|refresh|re-?analyze|reanalyze|re-?generate|regenerate)\b[^a-z0-9]*(?:\s+(?:the\s+)?(?:updated|latest|new|full|entire))?[.!]*$",
    )
    if any(re.match(pat, cleaned, re.IGNORECASE) for pat in instruction_patterns):
        return True
    if len(cleaned.split()) <= 10 and re.search(r"\b(?:re-?read|reread|regenerate|reanalyze|refresh)\b", cleaned):
        return True
    return False


def _parse_sections(raw_text: str) -> tuple[Optional[str], list[str], dict[str, list[str]]]:
    """Extract title, leading intro lines, and heading-grouped lines from Markdown or labeled text."""
    title: Optional[str] = None
    intro_lines: list[str] = []
    sections: dict[str, list[str]] = {}
    current_section: Optional[str] = None
    in_code_block = False
    raw_lines = raw_text.splitlines()
    idx = 0

    while idx < len(raw_lines):
        stripped = raw_lines[idx].strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            idx += 1
            continue
        if in_code_block:
            idx += 1
            continue

        # Support Setext headings (`Heading\n===` or `Heading\n---`)
        if (
            stripped
            and not re.match(r"^(?:[-*+]|\d+\.)\s+", stripped)
            and idx + 1 < len(raw_lines)
        ):
            next_line = raw_lines[idx + 1].strip()
            if re.match(r"^={3,}$", next_line):
                cleaned_h = _clean_title(stripped.rstrip(":"))
                if title is None and cleaned_h:
                    title = cleaned_h
                    current_section = "__intro__"
                idx += 2
                continue
            if re.match(r"^-{3,}$", next_line) and not re.match(r"^[-*+]?\s*$", stripped):
                heading_text = _strip_markdown(stripped).rstrip(":").strip().lower()
                if heading_text:
                    current_section = heading_text
                    sections.setdefault(current_section, [])
                idx += 2
                continue

        # Support ATX Markdown headings (`# Title`, `## Overview`, etc.)
        heading_match = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading_match:
            level = len(heading_match.group(1))
            heading_raw = _strip_markdown(heading_match.group(2)).rstrip(":").strip()
            if level == 1 and title is None and heading_raw:
                title = _clean_title(heading_raw)
                current_section = "__intro__"
            elif heading_raw:
                current_section = heading_raw.lower()
                sections.setdefault(current_section, [])
            idx += 1
            continue

        # Support standalone bold headings (`**Overview**` or `**Key Features:**`)
        bold_heading = re.match(r"^\*\*([A-Za-z][A-Za-z0-9 &/-]{1,50}):?\*\*$", stripped)
        if bold_heading:
            heading_text = bold_heading.group(1).strip().lower()
            current_section = heading_text
            sections.setdefault(current_section, [])
            idx += 1
            continue

        # Support labeled headings / project lines (`Project: Foo`, `Overview:`, `Key Features:`, etc.)
        if not re.match(r"^(?:[-*+]|\d+\.)\s+", stripped) and "://" not in stripped:
            label_match = re.match(r"^(?:\*\*)?([A-Za-z][A-Za-z0-9 &/-]{1,45})(?:\*\*)?:\s*(.*)$", stripped)
            if label_match:
                label_key = label_match.group(1).strip().lower()
                label_val = label_match.group(2).strip()
                if label_key in ("project", "project name", "title", "application", "app name"):
                    if title is None and label_val:
                        title = _clean_title(label_val)
                    current_section = "__intro__"
                    idx += 1
                    continue
                if not label_val:
                    current_section = label_key
                    sections.setdefault(current_section, [])
                    idx += 1
                    continue
                if label_key in _INLINE_SECTION_LABELS:
                    current_section = label_key
                    sections.setdefault(current_section, [])
                    sections[current_section].append(label_val)
                    idx += 1
                    continue

        if current_section is None or current_section == "__intro__":
            if stripped and not stripped.startswith("[![") and not stripped.startswith("!["):
                intro_lines.append(stripped)
        else:
            if stripped:
                sections[current_section].append(stripped)

        idx += 1

    return title, intro_lines, sections


def _extract_bullets(lines: list[str], limit: int = 12) -> list[str]:
    items: list[str] = []
    for line in lines:
        bullet_match = re.match(r"^(?:[-*+•]|\d+\.)\s+(.+)$", line)
        if bullet_match:
            clean = _strip_markdown(bullet_match.group(1))
            if clean and clean not in items:
                items.append(clean)
        if len(items) >= limit:
            break
    return items


def _extract_prose_or_items(lines: list[str], max_chars: int = 700) -> str:
    prose_parts = [
        _strip_markdown(re.sub(r"^(?:[-*+•]|\d+\.)\s+", "", line))
        for line in lines
        if line.strip() and not line.strip().startswith("[![") and not line.strip().startswith("![")
    ]
    joined = " ".join(part for part in prose_parts if part).strip()
    return joined[:max_chars].strip()


def _find_section_lines(sections: dict[str, list[str]], keywords: tuple[str, ...]) -> list[str]:
    matched: list[str] = []
    for heading, lines in sections.items():
        if any(kw in heading for kw in keywords):
            matched.extend(lines)
    return matched


def _detect_spoken_language(text: str) -> str:
    """Best-effort detection for non-ASCII READMEs; defaults to English."""
    if not text:
        return "English"
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    # Ignore common punctuation/emojis if very few characters are non-ASCII
    if non_ascii > max(30, len(text) * 0.25):
        return "Non-English"
    return "English"


def _join_limited(items: list[str], limit: int = 4) -> str:
    return ", ".join(items[:limit])


def _build_role_work_items(
    *,
    project_name: str,
    sections: dict[str, list[str]],
    corpus: str,
    tree_list: list[str],
    tech_stack: dict[str, list[str]],
    features: list[str],
) -> dict[str, list[str]]:
    """Derive role responsibilities strictly supported by README sections, stack, or file tree."""
    frontend_items: list[str] = []
    backend_items: list[str] = []
    ai_items: list[str] = []
    security_items: list[str] = []
    devops_items: list[str] = []

    languages = tech_stack["languages"]
    frameworks = tech_stack["frameworks"]
    tools = tech_stack["tools"]
    databases = tech_stack["databases"]

    role_lines = _find_section_lines(
        sections,
        ("team role", "role", "responsibilit", "team structure", "contributors"),
    )

    fe_stack = [t for t in (*languages, *frameworks) if t in ("HTML", "CSS", "JavaScript", "TypeScript", "React", "Next.js", "Vue.js", "Angular", "Tailwind CSS", "Bootstrap")]
    be_stack = [t for t in (*frameworks, *languages) if t in ("Node.js", "Express.js", "FastAPI", "Django", "Flask", "Spring Boot", "Python", "Go", "Rust", "Java", "PHP", "C#", "Ruby")]
    has_frontend_evidence = bool(fe_stack) or any("frontend" in p.lower() for p in tree_list) or bool(
        re.search(r"\b(frontend|web[- ]based|dashboard|ui|user interface)\b", corpus, re.IGNORECASE)
    )
    has_backend_evidence = bool(be_stack) or any("backend" in p.lower() or "api" in p.lower() for p in tree_list) or bool(
        re.search(r"\b(backend|api|server|endpoint)\b", corpus, re.IGNORECASE)
    )
    has_ai_evidence = bool(
        re.search(r"\b(ai|artificial intelligence|llm|ml|machine learning|embedding|rag|openai|gemini|neural|nlp)\b", corpus, re.IGNORECASE)
    )
    has_security_evidence = bool(
        re.search(r"\b(auth|authentication|authorization|oauth|jwt|login|registration|password|rbac|security|encrypt|permission|secret|webhook)\b", corpus, re.IGNORECASE)
    )
    has_devops_evidence = any(t in tools for t in ("Docker", "GitHub Actions", "Git", "GitHub", "Pytest", "Jest", "ESLint")) or any(
        "docker" in p.lower() or ".github" in p.lower() for p in tree_list
    ) or bool(re.search(r"\b(test|testing|pytest|jest|ci|cd|deploy|deployment|devops)\b", corpus, re.IGNORECASE))

    if role_lines:
        explicit_roles = _extract_bullets(role_lines, limit=12) or [
            _strip_markdown(line) for line in role_lines if _strip_markdown(line)
        ]
        for entry in explicit_roles:
            lowered = entry.lower()
            if ":" in entry:
                role_label, detail = [part.strip() for part in entry.split(":", 1)]
            else:
                role_label, detail = entry.strip(), ""

            if any(k in lowered for k in ("frontend", "ui", "ux", "client")):
                if detail:
                    frontend_items.append(f"{role_label}: {detail}")
                else:
                    stack_note = f" using {_join_limited(fe_stack)}" if fe_stack else ""
                    frontend_items.append(f"{role_label}: Build and maintain user interface views{stack_note}.")
            elif any(k in lowered for k in ("database", "db", "data engineer", "sql")):
                if detail:
                    backend_items.append(f"{role_label}: {detail}")
                else:
                    db_note = f" with {_join_limited(databases)}" if databases else ""
                    backend_items.append(f"{role_label}: Design schemas and manage data persistence{db_note}.")
            elif any(k in lowered for k in ("backend", "server", "api")):
                if detail:
                    backend_items.append(f"{role_label}: {detail}")
                else:
                    stack_note = f" using {_join_limited(be_stack)}" if be_stack else ""
                    backend_items.append(f"{role_label}: Implement server logic and API endpoints{stack_note}.")
            elif any(k in lowered for k in ("ai", "ml", "machine learning", "llm", "data science")):
                if detail:
                    ai_items.append(f"{role_label}: {detail}")
                else:
                    ai_items.append(f"{role_label}: Develop and evaluate AI/ML workflows.")
            elif any(k in lowered for k in ("security", "auth")):
                if detail:
                    security_items.append(f"{role_label}: {detail}")
                else:
                    auth_note = " (registration, login, and access control)" if has_security_evidence else ""
                    security_items.append(f"{role_label}: Handle authentication and security controls{auth_note}.")
            elif any(k in lowered for k in ("devops", "testing", "test", "qa", "infra", "deployment")):
                if detail:
                    devops_items.append(f"{role_label}: {detail}")
                else:
                    ops_tools = [t for t in tools if t in ("Docker", "Git", "GitHub", "GitHub Actions", "Pytest", "Jest", "ESLint")]
                    ops_note = f" using {_join_limited(ops_tools)}" if ops_tools else ""
                    devops_items.append(f"{role_label}: Coordinate testing, version control, and deployment workflows{ops_note}.")
            else:
                backend_items.append(f"{role_label}: {detail}" if detail else role_label)
    else:
        if has_frontend_evidence:
            stack_note = f" with {_join_limited(fe_stack)}" if fe_stack else ""
            frontend_items.append(f"Build and maintain user-facing views and workflows for {project_name}{stack_note}.")
        if has_backend_evidence or databases:
            parts: list[str] = []
            if has_backend_evidence:
                stack_note = f" using {_join_limited(be_stack)}" if be_stack else ""
                parts.append(f"Implement API routes and core application logic{stack_note}.")
            if databases:
                parts.append(f"Manage data storage and schema using {_join_limited(databases)}.")
            backend_items.extend(parts)
        if has_ai_evidence:
            ai_items.append("Develop and evaluate AI/ML workflows and model integrations.")
        if has_security_evidence:
            security_items.append("Implement user authentication, authorization boundaries, and security checks.")
        if has_devops_evidence:
            ops_tools = [t for t in tools if t in ("Docker", "GitHub Actions", "Git", "GitHub", "Pytest", "Jest", "ESLint")]
            ops_note = f" ({_join_limited(ops_tools)})" if ops_tools else ""
            devops_items.append(f"Maintain testing, version control, and deployment workflows{ops_note}.")

    # Add concise database focus under backend if databases exist in README without a Database role line
    if databases and role_lines and not any("database" in item.lower() or any(db.lower() in item.lower() for db in databases) for item in backend_items):
        backend_items.append(f"Manage database storage and queries with {_join_limited(databases)}.")

    # Never mention unused feature summary bloat
    _ = features

    return {
        "frontend": frontend_items,
        "backend": backend_items,
        "ai_ml": ai_items,
        "security": security_items,
        "devops": devops_items,
    }


def analyze_readme(
    *,
    repo_owner: str,
    repo_name: str,
    readme_text: Optional[str],
    file_tree: Optional[list[str]] = None,
    notes: Optional[str] = None,
    previous_answers: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Build a structured README summary payload with the GitHub README as primary source of truth."""
    raw = (readme_text or "").strip()
    notes_clean = (notes or "").strip()
    notes_is_instruction = _is_instruction_note(notes_clean)
    substantive_notes = "" if notes_is_instruction else notes_clean

    # Treat repository README as primary source of truth; use notes alone only when README is empty and user pasted real details
    using_pasted_fallback = not raw and bool(substantive_notes)
    is_empty = not raw and not using_pasted_fallback

    is_truncated = len(raw) > MAX_README_CHARS
    analyzed_readme = raw[:MAX_README_CHARS] if is_truncated else raw
    primary_text = analyzed_readme if raw else substantive_notes

    tree_list = file_tree or []
    corpus_parts = [primary_text]
    if raw and substantive_notes:
        corpus_parts.append(substantive_notes)
    if tree_list:
        corpus_parts.append("\n".join(tree_list))
    corpus = "\n".join(part for part in corpus_parts if part)

    parsed_title, intro_lines, sections = _parse_sections(primary_text)
    project_name = parsed_title or repo_name

    # 1. Project Purpose (prefer explicit Overview/Purpose section, fallback to leading intro prose)
    overview_lines = _find_section_lines(
        sections,
        ("overview", "purpose", "about", "summary", "introduction", "description"),
    )
    intro_prose = [line for line in intro_lines if not re.match(r"^(?:[-*+•]|\d+\.)\s+", line)]
    overview_prose = [line for line in overview_lines if not re.match(r"^(?:[-*+•]|\d+\.)\s+", line)]
    purpose_text = _extract_prose_or_items(overview_prose or intro_prose or overview_lines, max_chars=600)

    if is_empty:
        purpose_text = (
            f"No README content was found for {repo_owner}/{repo_name}. "
            "Add a README.md to the repository or paste a project description below so CodeCanopy can summarize it."
        )
    elif not purpose_text:
        purpose_text = MISSING_PURPOSE_MESSAGE
    elif raw and substantive_notes:
        # Keep README purpose intact and append clarification as secondary context only
        purpose_text = f"{purpose_text} (Team context: {_strip_markdown(substantive_notes)[:180]})"

    # 2. Problem Statement (strictly from README; clear missing message if absent)
    problem_lines = _find_section_lines(
        sections,
        ("problem", "motivation", "challenge", "background"),
    )
    problem_text = _extract_prose_or_items(problem_lines, max_chars=600)
    if is_empty:
        problem_text = "Not available: no README content was found for this repository."
    elif not problem_text:
        problem_text = MISSING_PROBLEM_MESSAGE

    # 3. Key Features (strictly from feature sections or leading bullets when no sections exist)
    feature_lines = _find_section_lines(
        sections,
        ("feature", "capabilit", "highlight", "what it does", "functionality"),
    )
    features = _extract_bullets(feature_lines, limit=12)
    if not features and feature_lines:
        features = [
            _strip_markdown(line)
            for line in feature_lines
            if _strip_markdown(line)
        ][:12]
    if not features and not sections and intro_lines:
        features = _extract_bullets(intro_lines, limit=12)
    if is_empty:
        features = []

    # 4. Tech Stack (strictly detected from README / substantive notes / file tree)
    tech_source = corpus
    languages = _detect_matches(tech_source, _LANGUAGE_PATTERNS)
    frameworks = _detect_matches(tech_source, _FRAMEWORK_PATTERNS)
    tools = _detect_matches(tech_source, _TOOL_PATTERNS)
    databases = _detect_matches(tech_source, _DATABASE_PATTERNS)
    tech_stack = {
        "languages": languages,
        "frameworks": frameworks,
        "tools": tools,
        "databases": databases,
    }

    # 5. Work by Role (strictly grounded in README roles/tech; never invent AI/ML or copy raw notes)
    if is_empty:
        work_by_role = {
            "frontend": [],
            "backend": [],
            "ai_ml": [],
            "security": [],
            "devops": [],
        }
    else:
        work_by_role = _build_role_work_items(
            project_name=project_name,
            sections=sections,
            corpus=primary_text + ("\n" + "\n".join(tree_list) if tree_list else ""),
            tree_list=tree_list,
            tech_stack=tech_stack,
            features=features,
        )

    # 6. Uncertain items
    uncertain_items: list[dict[str, Any]] = []
    prev_answers = previous_answers or {}

    if not is_empty:
        if not re.search(r"\b(auth|oauth|jwt|login|registration|session|security)\b", corpus, re.IGNORECASE):
            uncertain_items.append({
                "id": "u_auth",
                "question": "The README does not specify how authentication and user permissions are handled.",
                "assumption": "Not specified in README; clarify if authentication is required.",
                "user_answer": prev_answers.get("u_auth"),
            })
        if not databases:
            uncertain_items.append({
                "id": "u_db",
                "question": "No primary database engine was explicitly detected in the README.",
                "assumption": "Not specified in README; clarify your persistence layer if needed.",
                "user_answer": prev_answers.get("u_db"),
            })
        if not re.search(r"\b(test|testing|pytest|jest|vitest|ci|workflow|docker|deploy|devops)\b", corpus, re.IGNORECASE):
            uncertain_items.append({
                "id": "u_ops",
                "question": "Testing and deployment targets were not detailed in the README.",
                "assumption": "Not specified in README; clarify testing or hosting preferences if needed.",
                "user_answer": prev_answers.get("u_ops"),
            })
        if not uncertain_items:
            uncertain_items.append({
                "id": "u_scope",
                "question": "Are there any milestones or modules in the README you want prioritized first?",
                "assumption": "Milestones will follow the features and roles documented in the README.",
                "user_answer": prev_answers.get("u_scope"),
            })

    # 7. Confidence scoring
    if is_empty or len(primary_text) < 120:
        confidence = "low"
        confidence_reason = (
            "Low confidence: README is empty or very short; add details to your README or notes to improve accuracy."
        )
    elif (
        (features and (languages or frameworks or databases) and (len(primary_text) >= 300 or bool(substantive_notes)))
        or (len(primary_text) >= 600 and (overview_lines or problem_lines))
    ):
        confidence = "high"
        confidence_reason = (
            "High confidence: README provides clear project structure, capabilities, and technical context."
            if not substantive_notes
            else "High confidence: Summary built from your README with additional team context."
        )
    else:
        confidence = "medium"
        confidence_reason = (
            "Medium confidence: README covers key goals, though some technical or implementation details are missing."
        )

    return {
        "project_name": project_name[:255],
        "purpose": purpose_text,
        "problem_solved": problem_text,
        "features": features,
        "tech_stack": tech_stack,
        "work_by_role": work_by_role,
        "uncertain_items": uncertain_items,
        "confidence": confidence,
        "confidence_reason": confidence_reason,
        "readme_raw": analyzed_readme,
        "readme_last_updated": datetime.now(timezone.utc).strftime("%d %b, %Y") if raw else None,
        "is_truncated": is_truncated,
        "is_empty": is_empty,
        "detected_language": _detect_spoken_language(analyzed_readme),
    }


async def get_latest_summary(project_id: int, db: AsyncSession) -> Optional[ProjectSummary]:
    stmt = (
        select(ProjectSummary)
        .where(ProjectSummary.project_id == project_id)
        .order_by(ProjectSummary.version.desc())
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def create_summary_version(
    *,
    project: Project,
    db: AsyncSession,
    file_tree: Optional[list[str]] = None,
    notes: Optional[str] = None,
    previous_summary: Optional[ProjectSummary] = None,
) -> ProjectSummary:
    """Create and stage a new ProjectSummary version on the session (caller commits)."""
    previous_answers: dict[str, str] = {}
    if previous_summary and previous_summary.uncertain_items:
        for item in previous_summary.uncertain_items:
            if isinstance(item, dict) and item.get("id") and item.get("user_answer"):
                previous_answers[str(item["id"])] = str(item["user_answer"])

    analyzed = analyze_readme(
        repo_owner=project.repo_owner,
        repo_name=project.repo_name,
        readme_text=project.readme_text,
        file_tree=file_tree,
        notes=notes,
        previous_answers=previous_answers,
    )

    # Use Groq / configured LLM to generate the structured README summary when content is present
    from ai import ai_interface

    has_input = bool((project.readme_text or "").strip()) or bool((notes or "").strip())
    if has_input and ai_interface.is_configured():
        try:
            llm_summary = await ai_interface.summarize_readme(
                repo_owner=project.repo_owner,
                repo_name=project.repo_name,
                readme_text=analyzed["readme_raw"] or (project.readme_text or ""),
                file_tree=file_tree,
                notes=notes,
                previous_answers=previous_answers,
            )
            uncertain_items = llm_summary.get("uncertain_items") or []
            for item in uncertain_items:
                if isinstance(item, dict) and item.get("id") in previous_answers and not item.get("user_answer"):
                    item["user_answer"] = previous_answers[str(item["id"])]
            analyzed.update(
                {
                    "project_name": llm_summary["project_name"][:255],
                    "purpose": llm_summary["purpose"],
                    "problem_solved": llm_summary["problem_solved"],
                    "features": llm_summary["features"][:8],
                    "tech_stack": llm_summary["tech_stack"],
                    "work_by_role": llm_summary["work_by_role"],
                    "uncertain_items": uncertain_items,
                    "confidence": llm_summary["confidence"],
                    "confidence_reason": llm_summary["confidence_reason"],
                }
            )
        except Exception as exc:
            logger.warning(
                "LLM README summary failed for %s/%s, falling back to parser: %s",
                project.repo_owner,
                project.repo_name,
                exc,
            )

    next_version = (previous_summary.version + 1) if previous_summary else 1
    summary = ProjectSummary(
        project_id=project.id,
        version=next_version,
        project_name=analyzed["project_name"],
        purpose=analyzed["purpose"],
        problem_solved=analyzed["problem_solved"],
        features=analyzed["features"],
        tech_stack=analyzed["tech_stack"],
        work_by_role=analyzed["work_by_role"],
        uncertain_items=analyzed["uncertain_items"],
        confidence=analyzed["confidence"],
        confidence_reason=analyzed["confidence_reason"],
        readme_raw=analyzed["readme_raw"],
        readme_last_updated=analyzed["readme_last_updated"],
        is_truncated=analyzed["is_truncated"],
        is_empty=analyzed["is_empty"],
        detected_language=analyzed["detected_language"],
        edited_by_user=False,
        edited_sections={},
        notes=notes.strip() if notes and notes.strip() else None,
    )
    db.add(summary)
    return summary


async def ensure_initial_summary(project: Project, db: AsyncSession) -> ProjectSummary:
    """Return latest summary or safely create v1 if absent (handling concurrent requests)."""
    existing = await get_latest_summary(project.id, db)
    if existing:
        return existing
    summary = await create_summary_version(project=project, db=db)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await get_latest_summary(project.id, db)
        if existing:
            return existing
        raise
    await db.refresh(summary)
    return summary
