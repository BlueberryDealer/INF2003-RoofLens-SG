"""Settings, read once from the repo-root .env (git-ignored).

The API connects with the LEAST-PRIVILEGE accounts, never the admin ones:
    Postgres  APP_PG_USER     (migration 018: no bronze, no writes to silver/gold,
                               row-level security on the app schema)
    MongoDB   APP_MONGO_USER  (scripts/setup/create_mongo_app_user.py)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")


def _required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is not set in .env (see .env.example)")
    return value


@dataclass(frozen=True)
class Settings:
    pg_host: str = field(default_factory=lambda: os.getenv("POSTGRES_HOST", "localhost"))
    pg_port: str = field(default_factory=lambda: os.getenv("POSTGRES_PORT", "5432"))
    pg_db: str = field(default_factory=lambda: _required("POSTGRES_DB"))
    pg_user: str = field(default_factory=lambda: os.getenv("APP_PG_USER", "rooflens_app"))
    pg_password: str = field(default_factory=lambda: _required("APP_PG_PASSWORD"))

    mongo_host: str = field(default_factory=lambda: os.getenv("MONGO_HOST", "localhost"))
    mongo_port: str = field(default_factory=lambda: os.getenv("MONGO_PORT", "27017"))
    mongo_db: str = field(default_factory=lambda: _required("MONGO_DB"))
    mongo_user: str = field(default_factory=lambda: os.getenv("APP_MONGO_USER", "rooflens_app"))
    mongo_password: str = field(default_factory=lambda: _required("APP_MONGO_PASSWORD"))

    # Signs login tokens. Any long random string; changing it logs everyone out.
    jwt_secret: str = field(default_factory=lambda: _required("JWT_SECRET"))
    token_hours: int = 8

    # The React dev server (Vite) runs on another port, so the browser needs CORS.
    cors_origins: tuple[str, ...] = field(default_factory=lambda: tuple(
        os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")))


settings = Settings()
