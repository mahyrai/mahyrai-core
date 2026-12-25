"""Environment configuration for mahyrAI Core (dev, staging, production)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_ENV_ALIASES = {
    "dev": "dev",
    "development": "dev",
    "local": "dev",
    "stage": "staging",
    "staging": "staging",
    "prod": "production",
    "production": "production",
}

ENV_PROFILES = {
    "dev": {
        "label": "DEV",
        "host": "127.0.0.1",
        "port": 8000,
        "require_auth": True,
        "db_path": ROOT / "data" / "dev" / "testcases.db",
        "runs_dir": ROOT / "dashboard" / "runs" / "dev",
    },
    "staging": {
        "label": "STAGING",
        "host": "0.0.0.0",
        "port": 8001,
        "require_auth": True,
        "db_path": ROOT / "data" / "staging" / "testcases.db",
        "runs_dir": ROOT / "dashboard" / "runs" / "staging",
    },
    "production": {
        "label": "PROD",
        "host": "0.0.0.0",
        "port": 8000,
        "require_auth": True,
        "db_path": ROOT / "data" / "testcases.db",
        "runs_dir": ROOT / "dashboard" / "runs",
    },
}


def resolve_env() -> str:
    """Return canonical environment name: 'dev', 'staging', or 'production'."""
    raw = os.environ.get("MAHYRAI_ENV", "production").strip().lower()
    return _ENV_ALIASES.get(raw, "production")


def get_env_profile(env_name: str | None = None) -> dict:
    """Return the profile dict for the active or specified environment."""
    name = _ENV_ALIASES.get((env_name or "").strip().lower(), resolve_env()) if env_name else resolve_env()
    return {"env": name, **ENV_PROFILES[name]}


def get_db_path(env_name: str | None = None) -> Path:
    """Return SQLite DB path, respecting MAHYRAI_DB_PATH override."""
    override = os.environ.get("MAHYRAI_DB_PATH", "").strip()
    if override:
        p = Path(override)
        return p if p.is_absolute() else ROOT / p
    return get_env_profile(env_name)["db_path"]


def get_runs_dir(env_name: str | None = None) -> Path:
    """Return runs/evidence directory, respecting MAHYRAI_RUNS_DIR override."""
    override = os.environ.get("MAHYRAI_RUNS_DIR", "").strip()
    if override:
        p = Path(override)
        return p if p.is_absolute() else ROOT / p
    return get_env_profile(env_name)["runs_dir"]
