from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AISettings(BaseSettings):
    """AI provider configuration (defaults to Groq OpenAI-compatible API)."""

    AI_API_BASE_URL: str = "https://api.groq.com/openai/v1"
    AI_API_KEY: str | None = None
    GROQ_API_KEY: str | None = None
    AI_MODEL: str = "openai/gpt-oss-120b"
    AI_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = AISettings()
