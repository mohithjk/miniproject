"""README parsing and structured project summary generation service."""
from datetime import datetime, timezone
import re
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project, ProjectSummary

MAX_README_CHARS = 16000

_LANGUAGE_PATTERNS: list[tuple[str, str]] = [
    ("TypeScript", r"\btypescript\b|\.tsx?\b"),
    ("JavaScript", r"\bjavascript\b|\.jsx?\b|\bnode\.?js\b"),
    ("Python", r"\bpython\b|\.py\b|\bfastapi\b|\bdjango\b|\bflask\b|\bpytest\b"),
    ("Go", r"\bgolang\b|\bgo\.mod\b"),
    ("Rust", r"\brust\b|\bcargo\.toml\b"),
    ("Java", r"\bjava\b|\bspring\s*boot\b|\bmaven\b|\bgradle\b"),
    ("SQL", r"\bpostgresql\b|\bpostgres\b|\bsqlite\b|\bmysql\b|\bsql\b"),
]

_FRAMEWORK_PATTERNS: list[tuple[str, str]] = [
    ("Next.js", r"\bnext\.?js\b"),
    ("React", r"\breact\b"),
    ("FastAPI", r"\bfastapi\b"),
    ("Django", r"\bdjango\b"),
    ("Flask", r"\bflask\b"),
    ("Express", r"\bexpress\b"),
    ("Tailwind CSS", r"\btailwind\b"),
    ("SQLAlchemy", r"\bsqlalchemy\b"),
    ("Alembic", r"\balembic\b"),
    ("Pydantic", r"\bpydantic\b"),
]

_TOOL_PATTERNS: list[tuple[str, str]] = [
    ("Docker", r"\bdocker\b|dockerfile|docker-compose"),
    ("PostgreSQL", r"\bpostgres(?:ql)?\b"),
    ("Redis", r"\bredis\b"),
    ("MongoDB", r"\bmongodb\b"),
    ("SQLite", r"\bsqlite\b"),
    ("GitHub Actions", r"github\s+actions|\.github/workflows"),
    ("GitHub OAuth", r"github\s+oauth|\boauth\b"),
    ("Pytest", r"\bpytest\b"),
    ("ESLint", r"\beslint\b"),
]

_DATABASE_PATTERNS: list[tuple[str, str]] = [
    ("PostgreSQL", r"\bpostgres(?:ql)?\b"),
    ("SQLite", r"\bsqlite\b"),
    ("Redis", r"\bredis\b"),
    ("MongoDB", r"\bmongodb\b"),
    ("MySQL", r"\bmysql\b"),
]


def _strip_markdown(text: str) -> str:
    """Convert markdown snippets to clean plain text."""
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"[*_~]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _detect_matches(corpus: str, patterns: list[tuple[str, str]]) -> list[str]:
    found: list[str] = []
    for label, pattern in patterns:
        if re.search(pattern, corpus, re.IGNORECASE) and label not in found:
            found.append(label)
    return found


def _parse_sections(raw_text: str) -> tuple[Optional[str], list[str], dict[str, list[str]]]:
    """Extract H1 title, leading paragraphs, and heading-grouped lines."""
    title: Optional[str] = None
    intro_lines: list[str] = []
    sections: dict[str, list[str]] = {}
    current_section: Optional[str] = None
    in_code_block = False

    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue

        heading_match = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading_match:
            level = len(heading_match.group(1))
            heading_text = _strip_markdown(heading_match.group(2))
            if level == 1 and title is None and heading_text:
                title = heading_text
                current_section = "__intro__"
            else:
                current_section = heading_text.lower()
                sections.setdefault(current_section, [])
            continue

        if current_section is None or current_section == "__intro__":
            if stripped and not stripped.startswith("[![") and not stripped.startswith("!["):
                intro_lines.append(stripped)
        else:
            if stripped:
                sections[current_section].append(stripped)

    return title, intro_lines, sections


def _extract_bullets(lines: list[str], limit: int = 8) -> list[str]:
    items: list[str] = []
    for line in lines:
        bullet_match = re.match(r"^(?:[-*+]|\d+\.)\s+(.+)$", line)
        if bullet_match:
            clean = _strip_markdown(bullet_match.group(1))
            if clean and clean not in items:
                items.append(clean)
        if len(items) >= limit:
            break
    return items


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


def analyze_readme(
    *,
    repo_owner: str,
    repo_name: str,
    readme_text: Optional[str],
    file_tree: Optional[list[str]] = None,
    notes: Optional[str] = None,
    previous_answers: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Build a structured README summary payload from real repository data and optional user notes."""
    raw = (readme_text or "").strip()
    notes_clean = (notes or "").strip()
    is_empty = not raw and not notes_clean
    is_truncated = len(raw) > MAX_README_CHARS
    analyzed_readme = raw[:MAX_README_CHARS] if is_truncated else raw

    combined_source = "\n\n".join(part for part in (analyzed_readme, notes_clean) if part)
    tree_list = file_tree or []
    corpus = f"{combined_source}\n" + "\n".join(tree_list)

    parsed_title, intro_lines, sections = _parse_sections(analyzed_readme)
    project_name = parsed_title or repo_name

    # Purpose
    overview_lines = _find_section_lines(sections, ("overview", "about", "summary", "introduction", "description"))
    purpose_candidates = [
        _strip_markdown(line)
        for line in (intro_lines or overview_lines)
        if not re.match(r"^(?:[-*+]|\d+\.)\s+", line)
    ]
    purpose_text = " ".join(p for p in purpose_candidates if p)[:500].strip()

    if is_empty:
        purpose_text = (
            f"No README content was found for {repo_owner}/{repo_name}. "
            "Add a project description below so CodeCanopy can build an accurate team plan."
        )
    elif not purpose_text and notes_clean:
        purpose_text = _strip_markdown(notes_clean)[:500]
    elif not purpose_text:
        purpose_text = f"{project_name} ({repo_owner}/{repo_name}) repository connected for team coordination."
    elif notes_clean:
        purpose_text = f"{purpose_text} (Updated with team notes: {_strip_markdown(notes_clean)[:180]})"

    # Problem solved
    problem_lines = _find_section_lines(sections, ("problem", "motivation", "why", "background", "goal"))
    problem_text = " ".join(_strip_markdown(line) for line in problem_lines if line)[:500].strip()
    if is_empty:
        problem_text = "Waiting for repository overview or team notes to clarify the problem space."
    elif not problem_text:
        if notes_clean:
            problem_text = _strip_markdown(notes_clean)[:400]
        else:
            problem_text = (
                f"Coordinates development and delivery for {project_name} based on the documented workflow and modules."
            )

    # Features
    feature_lines = _find_section_lines(sections, ("feature", "capabilit", "highlight", "what it does", "architecture"))
    features = _extract_bullets(feature_lines, limit=8)
    if not features:
        all_lines = [line for lines in sections.values() for line in lines]
        features = _extract_bullets(all_lines, limit=8)
    if not features and notes_clean:
        features = _extract_bullets(notes_clean.splitlines(), limit=8) or [_strip_markdown(notes_clean)[:180]]
    if not features and not is_empty:
        section_titles = [h.title() for h in sections.keys() if h and h != "__intro__"][:6]
        features = section_titles or [f"Core implementation for {project_name}"]

    # Tech stack
    languages = _detect_matches(corpus, _LANGUAGE_PATTERNS)
    frameworks = _detect_matches(corpus, _FRAMEWORK_PATTERNS)
    tools = _detect_matches(corpus, _TOOL_PATTERNS)
    databases = _detect_matches(corpus, _DATABASE_PATTERNS)
    tech_stack = {
        "languages": languages,
        "frameworks": frameworks,
        "tools": tools,
        "databases": databases,
    }

    # Role breakdown
    frontend_items: list[str] = []
    backend_items: list[str] = []
    ai_items: list[str] = []
    security_items: list[str] = []
    devops_items: list[str] = []

    if any(f in frameworks or f in languages for f in ("Next.js", "React", "TypeScript", "JavaScript", "Tailwind CSS")) or any(
        "frontend" in p.lower() for p in tree_list
    ):
        frontend_items.append(f"Build and maintain user-facing components and workflows for {project_name}.")
    else:
        frontend_items.append(f"Implement interactive UI views and state integration for {project_name}.")

    if any(f in frameworks or f in languages for f in ("FastAPI", "Django", "Flask", "Express", "Python", "Go", "Rust", "Java")) or any(
        "backend" in p.lower() or "api" in p.lower() for p in tree_list
    ):
        backend_items.append("Implement API routes, data models, and business logic services.")
    else:
        backend_items.append("Build core application services and persistent data layer.")

    if re.search(r"\b(ai|llm|ml|model|embedding|rag|openai|gemini|agent)\b", corpus, re.IGNORECASE):
        ai_items.append("Develop and evaluate AI/ML workflows and model integrations.")
    else:
        ai_items.append("Support automation, scoring, or intelligent helper logic where needed.")

    if re.search(r"\b(auth|oauth|jwt|rbac|security|encrypt|permission|secret|webhook)\b", corpus, re.IGNORECASE):
        security_items.append("Enforce authentication, authorization boundaries, and secret protection.")
    else:
        security_items.append("Audit authentication, input validation, and access controls.")

    if any(t in tools for t in ("Docker", "GitHub Actions", "PostgreSQL")) or any(
        "docker" in p.lower() or ".github" in p.lower() for p in tree_list
    ):
        devops_items.append("Maintain container setup, migrations, CI pipelines, and environment config.")
    else:
        devops_items.append("Configure build scripts, automated tests, and deployment workflows.")

    if notes_clean:
        backend_items.append(f"Incorporate team focus: {_strip_markdown(notes_clean)[:140]}")

    work_by_role = {
        "frontend": frontend_items,
        "backend": backend_items,
        "ai_ml": ai_items,
        "security": security_items,
        "devops": devops_items,
    }

    # Uncertain items
    uncertain_items: list[dict[str, Any]] = []
    prev_answers = previous_answers or {}

    if not re.search(r"\b(auth|oauth|jwt|login|session)\b", corpus, re.IGNORECASE):
        uncertain_items.append({
            "id": "u_auth",
            "question": "The README does not specify how authentication and user permissions are handled.",
            "assumption": "Assumed standard session/token-based authentication with role checks.",
            "user_answer": prev_answers.get("u_auth"),
        })
    if not databases:
        uncertain_items.append({
            "id": "u_db",
            "question": "No primary database engine was explicitly detected in the README.",
            "assumption": "Assumed relational database persistence with schema migrations.",
            "user_answer": prev_answers.get("u_db"),
        })
    if not re.search(r"\b(test|pytest|jest|vitest|ci|workflow|docker|deploy)\b", corpus, re.IGNORECASE):
        uncertain_items.append({
            "id": "u_ops",
            "question": "Testing and deployment targets were not detailed in the README.",
            "assumption": "Assumed containerized local development and automated test verification.",
            "user_answer": prev_answers.get("u_ops"),
        })
    if not uncertain_items:
        uncertain_items.append({
            "id": "u_scope",
            "question": "Are there any milestones or modules in the README you want prioritized first?",
            "assumption": "Assumed core backend, frontend, and verification milestones should start in parallel.",
            "user_answer": prev_answers.get("u_scope"),
        })

    # Confidence scoring
    if is_empty or len(combined_source) < 150:
        confidence = "low"
        confidence_reason = (
            "Low confidence: README is empty or very short; add notes or paste details to improve accuracy."
        )
    elif len(combined_source) >= 700 and (features and (languages or frameworks)) or notes_clean:
        confidence = "high"
        confidence_reason = (
            "High confidence: README provides clear project structure, capabilities, and technical context."
            if not notes_clean
            else "High confidence: Summary refined using your README and additional team notes."
        )
    else:
        confidence = "medium"
        confidence_reason = (
            "Medium confidence: README covers key goals, though some stack or deployment details are inferred."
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
