from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AISettings(BaseSettings):
    """AI provider configuration loaded from environment variables or .env."""

    AI_API_BASE_URL: str = ""
    AI_API_KEY: str | None = None
    AI_MODEL: str = ""
    AI_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = AISettings()
