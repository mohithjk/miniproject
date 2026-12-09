import os
from typing import Optional
from urllib.parse import urlsplit

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables or .env."""

    PROJECT_NAME: str = "AI Project Coordinator"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/ai_coordinator"

    # Security
    SECRET_KEY: str = "supersecretjwtkey_must_be_changed_in_prod_at_least_32_bytes"
    FERNET_KEY: str = "3DrM-CaUx0MNUkhT9A4YIqj6815bNjImM_rxdnkfa20="
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days

    # CORS Allowed Origins (comma-separated string in env) + regex for Vercel & tunnels
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:5173,http://127.0.0.1:3000"
    CORS_ORIGIN_REGEX: str = (
        r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
        r"|^https://[a-zA-Z0-9-]+\.(vercel\.app|ngrok-free\.app|ngrok-free\.dev|ngrok\.app|ngrok\.io|trycloudflare\.com|loca\.lt)$"
    )

    # Webhook Base URL (set to "auto" to derive from incoming request origin)
    WEBHOOK_BASE_URL: str = "auto"

    # GitHub OAuth (set redirect URI to "auto" to derive from incoming request origin)
    GITHUB_CLIENT_ID: str = ""
    GITHUB_CLIENT_SECRET: str = ""
    GITHUB_REDIRECT_URI: str = "auto"

    # Google OAuth (Mentor Sign-In)
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "auto"

    # Completion Scoring Thresholds (Core Rule 4)
    SCORE_PR_MERGED: float = 0.5
    SCORE_CI_PASSED: float = 0.2
    SCORE_FILES_EXIST: float = 0.15
    SCORE_JUDGE_WEIGHT: float = 0.15
    AUTO_COMPLETE_THRESHOLD: float = 0.8
    CONFIRM_THRESHOLD: float = 0.5

    # Job Worker Config (Core Rule 5)
    MAX_JOB_ATTEMPTS: int = 3
    JOB_POLL_INTERVAL_SECONDS: float = 2.0
    INLINE_WORKER: bool = os.getenv("VERCEL") == "1"
    CRON_SECRET: Optional[str] = None

    # Optional Chat Notification Webhooks (Discord / Slack)
    DISCORD_WEBHOOK_URL: Optional[str] = None
    SLACK_WEBHOOK_URL: Optional[str] = None

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()


def resolve_public_origin(request, fallback: str = "http://localhost:3000") -> str:
    """Resolve the browser-facing origin (scheme + host) from proxy or request headers."""
    origin_header = (request.headers.get("origin") or "").strip()
    if origin_header and origin_header.lower() != "null":
        parsed = urlsplit(origin_header)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"

    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    if fwd_host:
        fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if fwd_proto not in {"http", "https"}:
            host_only = fwd_host.split(":")[0].lower()
            fwd_proto = "http" if host_only in {"localhost", "127.0.0.1", "0.0.0.0"} else "https"
        return f"{fwd_proto}://{fwd_host}"

    referer = (request.headers.get("referer") or "").strip()
    if referer:
        parsed = urlsplit(referer)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"

    host = (request.headers.get("host") or "").strip()
    if host and host.split(":")[0].lower() not in {"test", "testserver"} and host not in {
        "127.0.0.1:8000",
        "localhost:8000",
        "0.0.0.0:8000",
    }:
        scheme = request.url.scheme if request.url.scheme in {"http", "https"} else "http"
        return f"{scheme}://{host}"

    return fallback.rstrip("/")


def resolve_redirect_uri(configured_uri: str, request, default_path: str = "/auth/callback") -> str:
    """Return configured redirect URI or derive it dynamically when set to 'auto' or empty."""
    cleaned = (configured_uri or "").strip()
    if cleaned and cleaned.lower() != "auto":
        return cleaned
    return f"{resolve_public_origin(request)}{default_path}"


def resolve_webhook_base_url(
    configured_url: str,
    request,
    proxy_prefix: str = "/api-proxy",
) -> str:
    """Return configured webhook base URL or derive it dynamically when set to 'auto' or empty."""
    cleaned = (configured_url or "").strip()
    if cleaned and cleaned.lower() != "auto":
        return cleaned.rstrip("/")

    # Check if the request arrived directly at a distinct public backend host (e.g. my-api.vercel.app)
    host_header = (request.headers.get("host") or "").strip()
    origin_header = (request.headers.get("origin") or "").strip()
    origin_netloc = urlsplit(origin_header).netloc if origin_header else ""
    if (
        host_header
        and host_header.split(":")[0].lower() not in {"test", "testserver", "localhost", "127.0.0.1", "0.0.0.0"}
        and origin_netloc
        and host_header.lower() != origin_netloc.lower()
    ):
        proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if proto not in {"http", "https"}:
            proto = "https"
        return f"{proto}://{host_header}"

    origin = resolve_public_origin(request, fallback="http://localhost:8000")
    parsed = urlsplit(origin)
    if parsed.netloc in {"localhost:8000", "127.0.0.1:8000", "0.0.0.0:8000"}:
        return origin.rstrip("/")
    return f"{origin.rstrip('/')}{proxy_prefix}"
