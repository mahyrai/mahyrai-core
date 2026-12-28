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


def test_real_user_password_login_and_session(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    monkeypatch.setenv("MAHYRAI_REQUIRE_AUTH", "1")
    monkeypatch.setenv("MAHYRAI_ADMIN_KEY", "super-secret")

    from dashboard import auth
    u = auth.create_user("qa@acme.com", "pass1234", role="user", workspace_id="acme")
    assert u["email"] == "qa@acme.com"

    # Wrong password -> 401
    try:
        dash_app.auth_login({"email": "qa@acme.com", "password": "wrong"})
        assert False, "Expected HTTPException 401"
    except dash_app.HTTPException as exc:
        assert exc.status_code == 401

    # Valid email + password -> sets mahyrai_session cookie & resolves to acme
    lr = dash_app.auth_login({"email": "qa@acme.com", "password": "pass1234"})
    assert lr.status_code == 200
    body = json.loads(lr.body)
    assert body["workspace_id"] == "acme" and body["role"] == "user"
    set_cookie = lr.headers.get("set-cookie", "")
    assert "mahyrai_session=" in set_cookie
    sess_tok = set_cookie.split("mahyrai_session=", 1)[1].split(";", 1)[0]

    async def ok_next(_req):
        return dash_app.JSONResponse({"workspace_id": tc_db.resolve_workspace()})

    # Normal user session works on /api/subscription, blocked on /api/admin/overview
    r_ws = asyncio.run(dash_app.workspace_and_admin_middleware(
        _make_request("/api/subscription", cookies={"mahyrai_session": sess_tok}), ok_next
    ))
    assert r_ws.status_code == 200
    assert json.loads(r_ws.body)["workspace_id"] == "acme"

    r_adm = asyncio.run(dash_app.workspace_and_admin_middleware(
        _make_request("/api/admin/overview", cookies={"mahyrai_session": sess_tok}), ok_next
    ))
    assert r_adm.status_code == 401

    # Superadmin user can access /api/admin/overview even without X-Admin-Key header
    auth.create_user("boss@acme.com", "boss1234", role="superadmin", workspace_id="default")
    lr2 = dash_app.auth_login({"email": "boss@acme.com", "password": "boss1234"})
    tok2 = lr2.headers["set-cookie"].split("mahyrai_session=", 1)[1].split(";", 1)[0]
    r_adm2 = asyncio.run(dash_app.workspace_and_admin_middleware(
        _make_request("/api/admin/overview", cookies={"mahyrai_session": tok2}), ok_next
    ))
    assert r_adm2.status_code == 200

    # Standalone DB inspector endpoint lists tables & redacts password_hash
    db_res = dash_app.admin_db_inspect(table="users")
    assert db_res["selected"] == "users"
    assert "email" in db_res["columns"]
    pw_idx = db_res["columns"].index("password_hash")
    assert all(str(row[pw_idx]).endswith("…") for row in db_res["rows"])


def test_admin_create_user_with_tier(monkeypatch, tmp_path):
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "admin_user_tier.db")
    monkeypatch.setenv("MAHYRAI_REQUIRE_AUTH", "1")

    from dashboard import auth, subscription

    created = dash_app.admin_create_user({
        "email": "pro@acme.test",
        "password": "secret",
        "workspace_id": "acme-pro",
        "role": "user",
        "tier": "pro",
    })
    assert created["tier"] == "pro"
    assert created["workspace_id"] == "acme-pro"
    assert subscription.get_subscription("acme-pro")["tier"] == "pro"

    conn = tc_db.get_connection()
    try:
        ws_row = conn.execute("SELECT id, access_key FROM workspaces WHERE id = ?", ("acme-pro",)).fetchone()
    finally:
        conn.close()
    assert ws_row is not None
    assert ws_row[1] and ws_row[1].startswith("mhr_")

    try:
        dash_app.admin_create_user({
            "email": "bad@acme.test",
            "password": "secret",
            "workspace_id": "acme-bad",
            "role": "user",
            "tier": "invalid-tier",
        })
        assert False, "Expected HTTPException 400"
    except dash_app.HTTPException as exc:
        assert exc.status_code == 400

    assert all(u["email"] != "bad@acme.test" for u in auth.list_users())


def test_superadmin_sandbox_workspace_switcher(monkeypatch, tmp_path):
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "sandbox_ws.db")
    monkeypatch.setenv("MAHYRAI_ENV", "dev")
    monkeypatch.setenv("MAHYRAI_REQUIRE_AUTH", "1")

    from dashboard import auth, subscription

    admin_user = auth.create_user("boss@mahyrai.local", "secret123", role="superadmin", workspace_id="default")
    normal_user = auth.create_user("user@mahyrai.local", "secret123", role="user", workspace_id="rista-ws")
    admin_tok = auth.create_session(admin_user)
    user_tok = auth.create_session(normal_user)

    sess_cookie = auth.session_cookie_name()
    sb_cookie = auth.sandbox_ws_cookie_name()

    # Superadmin switches to sandbox-free -> sets cookie & enforces free tier
    req_admin = _make_request("/api/auth/sandbox-workspace", cookies={sess_cookie: admin_tok})
    r_sw = dash_app.switch_sandbox_workspace({"workspace_id": "sandbox-free"}, req_admin)
    assert r_sw.status_code == 200
    assert f"{sb_cookie}=sandbox-free" in r_sw.headers["set-cookie"]
    assert subscription.get_subscription("sandbox-free")["tier"] == "free"

    req_sb = _make_request("/", cookies={sess_cookie: admin_tok, sb_cookie: "sandbox-free"})
    assert auth.workspace_from_request(req_sb) == "sandbox-free"

    # Switching back to default clears override
    r_back = dash_app.switch_sandbox_workspace({"workspace_id": "default"}, req_admin)
    assert r_back.status_code == 200

    # Superadmin cannot switch to or forge a real user workspace
    try:
        dash_app.switch_sandbox_workspace({"workspace_id": "rista-ws"}, req_admin)
        assert False, "Expected HTTPException 400"
    except dash_app.HTTPException as exc:
        assert exc.status_code == 400

    req_forged = _make_request("/", cookies={sess_cookie: admin_tok, sb_cookie: "rista-ws"})
    assert auth.workspace_from_request(req_forged) == "default"

    # Non-superadmin gets 403 and cookie forgery is ignored
    req_user = _make_request("/api/auth/sandbox-workspace", cookies={sess_cookie: user_tok})
    try:
        dash_app.switch_sandbox_workspace({"workspace_id": "sandbox-free"}, req_user)
        assert False, "Expected HTTPException 403"
    except dash_app.HTTPException as exc:
        assert exc.status_code == 403

    req_user_forged = _make_request("/", cookies={sess_cookie: user_tok, sb_cookie: "sandbox-free"})
    assert auth.workspace_from_request(req_user_forged) == "rista-ws"


def test_workspace_id_validation_rejects_emails_and_bad_slugs(monkeypatch, tmp_path):
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "ws_validate.db")
    monkeypatch.setenv("MAHYRAI_REQUIRE_AUTH", "1")

    for bad_ws in ("rociana-test@mahyrai.local", "Bad Space", "UPPER", "../evil", "a"):
        try:
            dash_app.admin_create_user({
                "email": f"u_{hash(bad_ws) & 0xffff}@acme.test",
                "password": "secret",
                "workspace_id": bad_ws,
                "role": "user",
                "tier": "free",
            })
            assert False, f"Expected HTTPException 400 for user workspace_id={bad_ws!r}"
        except dash_app.HTTPException as exc:
            assert exc.status_code == 400

        try:
            dash_app.admin_create_workspace({"id": bad_ws, "name": "Bad", "tier": "free"})
            assert False, f"Expected HTTPException 400 for workspace id={bad_ws!r}"
        except dash_app.HTTPException as exc:
            assert exc.status_code == 400

    ok_user = dash_app.admin_create_user({
        "email": "rociana@acme.test",
        "password": "secret",
        "workspace_id": "rociana-ws",
        "role": "user",
        "tier": "free",
    })
    assert ok_user["workspace_id"] == "rociana-ws"
    ok_ws = dash_app.admin_create_workspace({"id": "team_01", "name": "Team 01", "tier": "pro"})
    assert ok_ws["id"] == "team_01"
