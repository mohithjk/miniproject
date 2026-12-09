import os
from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.config import settings


def prepare_async_database_url(raw_url: str) -> tuple[str, dict[str, Any]]:
    """Normalize PostgreSQL/Neon/SQLite URLs for SQLAlchemy async engines."""
    url = (raw_url or "").strip()
    connect_args: dict[str, Any] = {}

    if "sqlite" in url:
        connect_args["check_same_thread"] = False
        return url, connect_args

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]

    parsed = urlsplit(url)
    query_items = parse_qsl(parsed.query, keep_blank_values=True)
    filtered_items: list[tuple[str, str]] = []
    require_ssl = False

    for key, value in query_items:
        lower_key = key.lower()
        lower_val = value.lower()
        if lower_key == "sslmode":
            if lower_val in {"require", "verify-ca", "verify-full"}:
                require_ssl = True
            continue
        if lower_key == "channel_binding":
            # asyncpg does not accept channel_binding as a query keyword
            continue
        if lower_key == "ssl":
            if lower_val in {"require", "true", "1"}:
                require_ssl = True
            continue
        filtered_items.append((key, value))

    if require_ssl:
        connect_args["ssl"] = True

    clean_url = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(filtered_items), parsed.fragment)
    )
    return clean_url, connect_args


# Engine setup
_db_url, _connect_args = prepare_async_database_url(settings.DATABASE_URL)
engine_kwargs: dict[str, Any] = {"echo": False, "connect_args": _connect_args}
if "sqlite" not in _db_url:
    if os.getenv("VERCEL") == "1" or os.getenv("SERVERLESS") == "1":
        engine_kwargs["poolclass"] = NullPool
    else:
        engine_kwargs["pool_pre_ping"] = True

engine = create_async_engine(_db_url, **engine_kwargs)

# Async session factory
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy models."""
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency for obtaining an async database session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
