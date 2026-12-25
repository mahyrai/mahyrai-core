"""Unit tests for dev / staging / production environment schema."""
from __future__ import annotations

from pathlib import Path

from config import environments as envs


def test_env_resolution_and_aliases(monkeypatch):
    monkeypatch.delenv("MAHYRAI_ENV", raising=False)
    monkeypatch.delenv("MAHYRAI_DB_PATH", raising=False)
    monkeypatch.delenv("MAHYRAI_RUNS_DIR", raising=False)

    assert envs.resolve_env() == "production"

    monkeypatch.setenv("MAHYRAI_ENV", "dev")
    assert envs.resolve_env() == "dev"
    assert envs.get_env_profile()["label"] == "DEV"
    assert envs.get_db_path() == envs.ROOT / "data" / "dev" / "testcases.db"
    assert envs.get_runs_dir() == envs.ROOT / "dashboard" / "runs" / "dev"

    monkeypatch.setenv("MAHYRAI_ENV", "staging")
    assert envs.resolve_env() == "staging"
    assert envs.get_env_profile()["label"] == "STAGING"
    assert envs.get_db_path() == envs.ROOT / "data" / "staging" / "testcases.db"
    assert envs.get_runs_dir() == envs.ROOT / "dashboard" / "runs" / "staging"
    assert envs.get_db_path("staging") != envs.get_db_path("dev")
    assert envs.get_runs_dir("staging") != envs.get_runs_dir("dev")

    monkeypatch.setenv("MAHYRAI_ENV", "prod")
    assert envs.resolve_env() == "production"
    assert envs.get_env_profile()["label"] == "PROD"
    assert envs.get_db_path() == envs.ROOT / "data" / "testcases.db"
    assert envs.get_runs_dir() == envs.ROOT / "dashboard" / "runs"


def test_env_path_overrides(monkeypatch):
    monkeypatch.setenv("MAHYRAI_ENV", "dev")
    monkeypatch.setenv("MAHYRAI_DB_PATH", "data/custom.db")
    monkeypatch.setenv("MAHYRAI_RUNS_DIR", "/tmp/mahyrai-runs-test")

    assert envs.get_db_path() == envs.ROOT / "data" / "custom.db"
    assert envs.get_runs_dir() == Path("/tmp/mahyrai-runs-test")


def test_stg_and_dev_account_env_guards(monkeypatch, tmp_path):
    import pytest
    from fastapi import HTTPException
    from starlette.requests import Request
    import db as tc_db
    from dashboard import app as dash_app, auth

    def _req(host: str) -> Request:
        return Request({"type": "http", "method": "POST", "path": "/api/auth/login",
                        "headers": [(b"host", host.encode())], "query_string": b""})

    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "test.db")
    auth.create_user("free-stg@mahyrai.local", "mahyra-free", role="user", workspace_id="free-ws")
    auth.create_user("free-dev@mahyrai.local", "mahyra-free", role="user", workspace_id="free-ws")

    monkeypatch.setenv("MAHYRAI_ENV", "dev")
    with pytest.raises(HTTPException) as exc1:
        dash_app.auth_login({"email": "free-stg@mahyrai.local", "password": "mahyra-free"}, _req("127.0.0.1:8000"))
    assert exc1.value.status_code == 403
    assert dash_app.auth_login({"email": "free-dev@mahyrai.local", "password": "mahyra-free"}, _req("127.0.0.1:8000")).status_code == 200

    monkeypatch.setenv("MAHYRAI_ENV", "staging")
    with pytest.raises(HTTPException) as exc2:
        dash_app.auth_login({"email": "free-stg@mahyrai.local", "password": "mahyra-free"}, _req("127.0.0.1:8001"))
    assert exc2.value.status_code == 403
    with pytest.raises(HTTPException) as exc3:
        dash_app.auth_login({"email": "free-dev@mahyrai.local", "password": "mahyra-free"}, _req("demo.trycloudflare.com"))
    assert exc3.value.status_code == 403
    assert dash_app.auth_login({"email": "free-stg@mahyrai.local", "password": "mahyra-free"}, _req("demo.trycloudflare.com")).status_code == 200


def test_per_workspace_tc_code_uniqueness(monkeypatch, tmp_path):
    import sqlite3
    import pytest
    import db as tc_db

    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "tenant_unique.db")
    conn = tc_db.get_connection()
    conn.execute("INSERT INTO test_cases (code, title, module, workspace_id) VALUES ('TC_DONOR_01', 'Free', 'Web Donor RSCM', 'free-ws')")
    conn.execute("INSERT INTO test_cases (code, title, module, workspace_id) VALUES ('TC_DONOR_01', 'Pro', 'Web Donor RSCM', 'pro-ws')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO test_cases (code, title, module, workspace_id) VALUES ('TC_DONOR_01', 'Dup', 'Web Donor RSCM', 'pro-ws')")
    conn.close()
