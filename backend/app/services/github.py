"""GitHub API integration service for fetching repository content, commits, and registering webhooks."""
import base64
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, status

GITHUB_API_BASE = "https://api.github.com"


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "AI-Project-Coordinator",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _extract_github_error(response: httpx.Response, fallback: str) -> str:
    try:
        data = response.json()
        if isinstance(data, dict):
            errors = data.get("errors")
            if isinstance(errors, list) and errors:
                first = errors[0]
                if isinstance(first, dict) and first.get("message"):
                    return str(first["message"])
            if data.get("message"):
                return str(data["message"])
    except ValueError:
        pass
    return fallback


async def list_user_repos(token: str) -> list[dict[str, Any]]:
    """List repositories accessible to the authenticated GitHub user."""
    url = f"{GITHUB_API_BASE}/user/repos"
    params = {
        "sort": "updated",
        "direction": "desc",
        "per_page": 100,
        "affiliation": "owner,collaborator,organization_member",
    }
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(url, headers=_headers(token), params=params)
        if response.status_code == status.HTTP_200_OK:
            repos = response.json()
            return [
                {
                    "id": repo["id"],
                    "name": repo["name"],
                    "full_name": repo["full_name"],
                    "owner": repo["owner"]["login"],
                    "description": repo.get("description") or "",
                    "private": bool(repo.get("private", False)),
                    "default_branch": repo.get("default_branch") or "main",
                    "html_url": repo.get("html_url") or "",
                    "language": repo.get("language"),
                    "updated_at": repo.get("updated_at"),
                }
                for repo in repos
                if isinstance(repo, dict) and repo.get("owner")
            ]
        if response.status_code == status.HTTP_401_UNAUTHORIZED:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="GitHub session expired. Please sign in again with GitHub.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_extract_github_error(
                response,
                f"GitHub API error listing repositories ({response.status_code})",
            ),
        )


async def create_repository(
    token: str,
    name: str,
    description: str = "",
    private: bool = False,
) -> dict[str, Any]:
    """Create a new GitHub repository under the authenticated user's account."""
    url = f"{GITHUB_API_BASE}/user/repos"
    payload = {
        "name": name,
        "description": description,
        "private": private,
        "auto_init": False,
    }
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(url, headers=_headers(token), json=payload)
        if response.status_code in (status.HTTP_201_CREATED, status.HTTP_200_OK):
            repo = response.json()
            return {
                "id": repo["id"],
                "name": repo["name"],
                "full_name": repo["full_name"],
                "owner": repo["owner"]["login"],
                "description": repo.get("description") or "",
                "private": bool(repo.get("private", False)),
                "default_branch": repo.get("default_branch") or "main",
                "html_url": repo.get("html_url") or "",
            }
        if response.status_code == status.HTTP_401_UNAUTHORIZED:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="GitHub session expired. Please sign in again with GitHub.",
            )
        if response.status_code == status.HTTP_403_FORBIDDEN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_extract_github_error(
                    response,
                    "GitHub token does not have permission to create this repository (try creating a public repository).",
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_extract_github_error(
                response,
                f"Could not create GitHub repository ({response.status_code})",
            ),
        )


async def create_or_update_readme(
    token: str,
    repo_owner: str,
    repo_name: str,
    content: str,
    message: str = "docs: add README.md for CodeCanopy project plan",
) -> dict[str, Any]:
    """Create or update README.md in the target GitHub repository."""
    url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/contents/README.md"
    encoded_content = base64.b64encode(content.encode("utf-8")).decode("ascii")
    payload: dict[str, Any] = {
        "message": message,
        "content": encoded_content,
    }

    async with httpx.AsyncClient(timeout=20) as client:
        existing = await client.get(url, headers=_headers(token))
        if existing.status_code == status.HTTP_200_OK:
            existing_data = existing.json()
            if isinstance(existing_data, dict) and existing_data.get("sha"):
                payload["sha"] = existing_data["sha"]

        response = await client.put(url, headers=_headers(token), json=payload)
        if response.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED):
            return response.json()

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_extract_github_error(
                response,
                f"Failed to commit README.md to GitHub ({response.status_code})",
            ),
        )


async def fetch_readme(token: str, repo_owner: str, repo_name: str) -> Optional[str]:
    """Fetch raw README content from GitHub repository."""
    url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/readme"
    headers = _headers(token)
    headers["Accept"] = "application/vnd.github.raw+json"

    async with httpx.AsyncClient() as client:
        response = await client.get(url, headers=headers)
        if response.status_code == status.HTTP_200_OK:
            return response.text
        if response.status_code == status.HTTP_404_NOT_FOUND:
            return None
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"GitHub API error fetching README: {response.status_code} {response.text}",
        )


async def fetch_file_tree(token: str, repo_owner: str, repo_name: str) -> list[str]:
    """Fetch recursive list of file paths (blobs) for the repository default branch."""
    async with httpx.AsyncClient() as client:
        repo_url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}"
        repo_resp = await client.get(repo_url, headers=_headers(token))
        if repo_resp.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository {repo_owner}/{repo_name} not found on GitHub",
            )
        if repo_resp.status_code != status.HTTP_200_OK:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"GitHub API error fetching repo info: {repo_resp.text}",
            )

        default_branch = repo_resp.json().get("default_branch", "main")

        tree_url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/git/trees/{default_branch}?recursive=1"
        tree_resp = await client.get(tree_url, headers=_headers(token))
        if tree_resp.status_code != status.HTTP_200_OK:
            return []

        tree_data = tree_resp.json().get("tree", [])
        return [item["path"] for item in tree_data if item.get("type") == "blob"]


async def fetch_repository_context(
    token: str,
    repo_owner: str,
    repo_name: str,
    file_tree: list[str],
) -> dict[str, Any]:
    """Fetch a bounded set of repository evidence for AI planning."""
    preferred = (
        "package.json", "pyproject.toml", "requirements.txt", "docker-compose.yml",
        "dockerfile", "readme", "next.config", "vite.config", "tsconfig.json",
        "manage.py", "main.py", "app.py",
    )
    selected: list[str] = []
    for path in file_tree:
        lower = path.lower()
        if lower in preferred or lower.endswith(tuple(preferred)):
            selected.append(path)
    if not selected:
        selected = [
            path for path in file_tree
            if path.lower().endswith((".py", ".ts", ".tsx", ".js", ".json", ".yml", ".yaml"))
        ][:20]

    selected = list(dict.fromkeys(selected))[:25]
    excerpts: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            repo_info = await client.get(
                f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}",
                headers=_headers(token),
            )
            branch = repo_info.json().get("default_branch", "main") if repo_info.status_code == 200 else "main"
        except (AttributeError, httpx.HTTPError):
            branch = "main"
        for path in selected:
            try:
                response = await client.get(
                    f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/contents/{path}",
                    params={"ref": branch},
                    headers={**_headers(token), "Accept": "application/vnd.github.raw+json"},
                )
                if response.status_code == 200:
                    text = response.text.replace("\x00", "")[:6000]
                    excerpts[path] = text
            except (AttributeError, httpx.HTTPError):
                continue

    return {
        "default_branch": branch,
        "selected_paths": selected,
        "source_excerpts": excerpts,
    }


async def fetch_commit(token: str, repo_owner: str, repo_name: str, sha: str) -> dict[str, Any]:
    """Fetch detailed commit information including modified/added files."""
    url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/commits/{sha}"
    async with httpx.AsyncClient() as client:
        response = await client.get(url, headers=_headers(token))
        if response.status_code == status.HTTP_200_OK:
            return response.json()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"GitHub API error fetching commit {sha}: {response.status_code} {response.text}",
        )


async def list_recent_commits(
    token: str,
    repo_owner: str,
    repo_name: str,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Fetch the most recent pushed commits from a GitHub repository."""
    url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/commits"
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(url, headers=_headers(token), params={"per_page": min(max(1, limit), 30)})
        if response.status_code == status.HTTP_200_OK:
            items = response.json()
            commits: list[dict[str, Any]] = []
            for item in items:
                if not isinstance(item, dict) or not item.get("sha"):
                    continue
                commit_obj = item.get("commit") or {}
                author_obj = item.get("author") or {}
                commit_author = commit_obj.get("author") or {}
                commits.append(
                    {
                        "sha": item["sha"],
                        "message": commit_obj.get("message") or "",
                        "author_login": author_obj.get("login") or commit_author.get("name"),
                        "committed_at": commit_author.get("date"),
                    }
                )
            return commits
        if response.status_code == status.HTTP_409_CONFLICT:
            # Empty repository (no commits yet)
            return []
        if response.status_code == status.HTTP_401_UNAUTHORIZED:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="GitHub session expired. Please sign in again with GitHub.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_extract_github_error(
                response,
                f"GitHub API error fetching recent commits ({response.status_code})",
            ),
        )


async def fetch_latest_workflow_status(
    token: str,
    repo_owner: str,
    repo_name: str,
) -> Optional[dict[str, Any]]:
    """Fetch the latest GitHub Actions workflow run status if CI is configured."""
    url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/actions/runs"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(url, headers=_headers(token), params={"per_page": 5})
            if response.status_code != status.HTTP_200_OK:
                return None
            runs = response.json().get("workflow_runs") or []
            if not runs:
                return None
            latest = runs[0]
            return {
                "name": latest.get("name") or "CI",
                "status": latest.get("status") or "unknown",
                "conclusion": latest.get("conclusion"),
                "head_sha": latest.get("head_sha"),
                "html_url": latest.get("html_url"),
            }
    except httpx.HTTPError:
        return None


async def register_webhook(
    token: str,
    repo_owner: str,
    repo_name: str,
    webhook_url: str,
    webhook_secret: str,
) -> dict[str, Any]:
    """Register repository webhook on GitHub for push, PR, and workflow events."""
    url = f"{GITHUB_API_BASE}/repos/{repo_owner}/{repo_name}/hooks"
    payload = {
        "name": "web",
        "active": True,
        "events": ["push", "pull_request", "workflow_run", "ping"],
        "config": {
            "url": webhook_url,
            "content_type": "json",
            "secret": webhook_secret,
            "insecure_ssl": "0",
        },
    }

    parsed_webhook = urlsplit(webhook_url)
    is_local_webhook = parsed_webhook.hostname in {"localhost", "127.0.0.1", "0.0.0.0"}

    async with httpx.AsyncClient() as client:
        response = await client.post(url, headers=_headers(token), json=payload)
        if response.status_code in (status.HTTP_201_CREATED, status.HTTP_200_OK):
            return response.json()

        if response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY:
            return {"status": "already_exists", "message": "Hook already configured"}

        if is_local_webhook and response.status_code in (
            status.HTTP_400_BAD_REQUEST,
            status.HTTP_403_FORBIDDEN,
            status.HTTP_404_NOT_FOUND,
        ):
            return {
                "status": "skipped_local",
                "message": "Skipped GitHub webhook registration for localhost URL",
            }

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to register GitHub webhook: {response.status_code} {response.text}",
        )
