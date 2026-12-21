"""Unit tests for Workspace Auth & Super-User Admin Key guard (CORE-03)."""
import asyncio
import json
import sys
from pathlib import Path

from starlette.requests import Request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db as tc_db  # noqa: E402
from dashboard import app as dash_app, cms  # noqa: E402


def _setup_tmp_db(tmp_path, monkeypatch):
    tmp_db = tmp_path / "test_auth.db"
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_db)
    monkeypatch.setenv("WORKSPACE_ID", "default")


def _make_request(path: str, method: str = "GET", headers: dict | None = None, cookies: dict | None = None) -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        raw_headers.append((b"cookie", cookie_str.encode()))
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": raw_headers,
    }
    return Request(scope)


def test_admin_key_guard_and_login(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    monkeypatch.setenv("MAHYRAI_ADMIN_KEY", "secret-admin-123")

    async def ok_next(_req):
        return dash_app.JSONResponse({"ok": True})

    # Without admin key -> 401
    r1 = asyncio.run(dash_app.workspace_and_admin_middleware(_make_request("/api/admin/overview"), ok_next))
    assert r1.status_code == 401

    # Wrong admin key -> 401
    r2 = asyncio.run(dash_app.workspace_and_admin_middleware(
        _make_request("/api/admin/overview", headers={"X-Admin-Key": "wrong"}), ok_next
    ))
    assert r2.status_code == 401

    # Valid admin key -> 200
    r3 = asyncio.run(dash_app.workspace_and_admin_middleware(
        _make_request("/api/admin/overview", headers={"X-Admin-Key": "secret-admin-123"}), ok_next
    ))
    assert r3.status_code == 200


def test_workspace_auth_isolation(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    monkeypatch.setenv("MAHYRAI_REQUIRE_AUTH", "1")
    monkeypatch.delenv("MAHYRAI_ADMIN_KEY", raising=False)

    ws_acme = cms.upsert_workspace("acme", name="Acme", tier="pro")
    key = ws_acme["access_key"]
    assert key.startswith("mhr_")

    async def ok_next(_req):
        return dash_app.JSONResponse({"workspace_id": tc_db.resolve_workspace()})

    # Unauthenticated API call -> 401
    r1 = asyncio.run(dash_app.workspace_and_admin_middleware(_make_request("/api/subscription"), ok_next))
    assert r1.status_code == 401

    # Health remains accessible
    r_health = asyncio.run(dash_app.workspace_and_admin_middleware(_make_request("/api/health"), ok_next))
    assert r_health.status_code == 200

    # Login endpoint sets cookie & returns acme
    lr = dash_app.auth_login({"access_key": key})
    assert lr.status_code == 200
    assert json.loads(lr.body)["workspace_id"] == "acme"

    # Request with X-Workspace-Key resolves ContextVar to acme
    r_auth = asyncio.run(dash_app.workspace_and_admin_middleware(
        _make_request("/api/subscription", headers={"X-Workspace-Key": key}), ok_next
    ))
    assert r_auth.status_code == 200
    assert json.loads(r_auth.body)["workspace_id"] == "acme"
