"""Unit tests for Batch 1 security hardening (crypto, rate limit, guards, retention)."""
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.requests import Request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db as tc_db  # noqa: E402
import secrets_crypto  # noqa: E402
from dashboard import app as dash_app, auth, cms  # noqa: E402


def _setup_tmp_db(tmp_path, monkeypatch):
    tmp_db = tmp_path / "test_sec.db"
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_db)
    monkeypatch.setenv("WORKSPACE_ID", "default")
    monkeypatch.setenv("MAHYRA_DATA_KEY", "unit-test-master-key-123")
    tc_db.get_connection().close()


def _make_request(path: str, method: str = "GET", headers: dict | None = None) -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "scheme": "http",
        "headers": raw_headers,
    }
    return Request(scope)


def test_secrets_crypto_encrypts_sensitive_vars_only(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    assert secrets_crypto.is_sensitive_key("password") is True
    assert secrets_crypto.is_sensitive_key("api_token") is True
    assert secrets_crypto.is_sensitive_key("_precondition") is False
    assert secrets_crypto.is_sensitive_key("email") is False

    enc_pw = secrets_crypto.encrypt_var("password", "Rahasia123!")
    assert enc_pw.startswith("enc:v1:")
    assert "Rahasia123!" not in enc_pw
    assert secrets_crypto.decrypt_var(enc_pw) == "Rahasia123!"

    # Non-sensitive and legacy plaintext values pass through unchanged
    assert secrets_crypto.encrypt_var("email", "user@example.com") == "user@example.com"
    assert secrets_crypto.decrypt_var("legacy-plain") == "legacy-plain"

    # Tampering must fail integrity verification
    tampered = enc_pw[:-4] + ("AAAA" if not enc_pw.endswith("AAAA") else "BBBB")
    with pytest.raises(ValueError):
        secrets_crypto.decrypt_var(tampered)


def test_db_test_vars_encrypted_at_rest_and_decrypted_for_run(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    conn = tc_db.get_connection()
    conn.execute(
        "INSERT INTO test_cases (code, title, module, workspace_id) VALUES (?, ?, ?, ?)",
        ("TC_SEC_01", "Login", "auth", "default"),
    )
    conn.commit()

    steps_file = tmp_path / "steps.json"
    steps_file.write_text(json.dumps({
        "TC_SEC_01": {
            "steps": [{"action": "login", "test_data": "x", "expected": "ok"}],
            "test_data": {"email": "a@b.com", "password": "SuperSecretPassword!"},
        }
    }))
    tc_db.seed_steps_from_json(conn, steps_file)

    raw_pw = conn.execute(
        "SELECT value FROM test_vars WHERE key = 'password'"
    ).fetchone()[0]
    conn.close()
    assert raw_pw.startswith("enc:v1:")
    assert "SuperSecretPassword!" not in raw_pw

    run_vars = tc_db.vars_for_run(code="TC_SEC_01")
    assert run_vars["email"] == "a@b.com"
    assert run_vars["password"] == "SuperSecretPassword!"

    # Updating via dashboard API also encrypts at rest and decrypts on detail read
    dash_app.update_scenario("TC_SEC_01", {"vars": {"email": "b@b.com", "password": "UpdatedSecret99"}})
    detail = dash_app.scenario_detail("TC_SEC_01")
    assert dict((v["key"], v["value"]) for v in detail["vars"])["password"] == "UpdatedSecret99"


def test_login_rate_limiter_and_https_cookie(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    auth._login_failures.clear()
    auth.create_user("rate@mahyrai.local", "correct-pw", workspace_id="default")

    req = _make_request("/api/auth/login", method="POST", headers={"x-forwarded-proto": "https"})
    for _ in range(auth.LOGIN_RATE_LIMIT_MAX):
        with pytest.raises(HTTPException) as exc:
            dash_app.auth_login({"email": "rate@mahyrai.local", "password": "wrong"}, req)
        assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc_429:
        dash_app.auth_login({"email": "rate@mahyrai.local", "password": "correct-pw"}, req)
    assert exc_429.value.status_code == 429

    # Fresh IP succeeds and sets Secure cookie over HTTPS
    req_ok = _make_request(
        "/api/auth/login",
        method="POST",
        headers={"x-forwarded-proto": "https", "x-forwarded-for": "10.0.0.99"},
    )
    resp = dash_app.auth_login({"email": "rate@mahyrai.local", "password": "correct-pw"}, req_ok)
    set_cookie = resp.headers.get("set-cookie", "")
    assert "Secure" in set_cookie


def test_ui_route_guards_redirect_when_auth_required(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    monkeypatch.setattr(auth, "auth_required", lambda: True)
    monkeypatch.setattr(auth, "workspace_from_request", lambda _r: None)

    for path, fn in [
        ("/bank", dash_app.scenario_bank),
        ("/runner", dash_app.runner_legacy),
        ("/tasks", dash_app.taskboard_page),
        ("/journey", dash_app.journey_page),
    ]:
        resp = fn(_make_request(path))
        assert resp.status_code == 302
        assert resp.headers["location"] == f"/login?next={path}"


def test_retention_policy_and_delete_run(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(dash_app, "RUNS", runs_dir)

    old_run = runs_dir / "20260101-old"
    old_run.mkdir()
    (old_run / "meta.json").write_text(json.dumps({"workspace_id": "default"}))
    old_ts = time.time() - (10 * 86400)
    os.utime(old_run / "meta.json", (old_ts, old_ts))

    fresh_run = runs_dir / "20261222-fresh"
    fresh_run.mkdir()
    (fresh_run / "meta.json").write_text(json.dumps({"workspace_id": "default"}))

    other_run = runs_dir / "20261222-other"
    other_run.mkdir()
    (other_run / "meta.json").write_text(json.dumps({"workspace_id": "pro-ws"}))

    purged = cms.purge_expired_runs(runs_dir, max_age_by_ws={"default": 7, "pro-ws": 90})
    assert purged == 1
    assert not old_run.exists()
    assert fresh_run.exists()

    # Anti-IDOR: deleting another workspace's run returns 404
    with pytest.raises(HTTPException) as exc:
        dash_app.delete_run("20261222-other")
    assert exc.value.status_code == 404
    assert other_run.exists()

    # Deleting own workspace run succeeds
    res = dash_app.delete_run("20261222-fresh")
    assert res["ok"] is True
    assert not fresh_run.exists()


def test_mask_vars_redacts_sensitive_keys_in_meta_json(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)

    sample = {
        "email": "a@b.com",
        "password": "secret",
        "wrongPassword": "bad",
        "emptyPass": "",
    }
    masked = secrets_crypto.mask_vars(sample)
    assert masked == {
        "email": "a@b.com",
        "password": "***",
        "wrongPassword": "***",
        "emptyPass": "",
    }
    # Must not mutate caller dict
    assert sample["password"] == "secret"
    assert sample["wrongPassword"] == "bad"
    assert secrets_crypto.mask_vars(None) is None

    # Defensive redaction on _load_meta for legacy meta.json files
    legacy_dir = tmp_path / "legacy_run"
    legacy_dir.mkdir()
    (legacy_dir / "meta.json").write_text(json.dumps({"id": "legacy", "vars": sample}))
    loaded = dash_app._load_meta(legacy_dir)
    assert loaded["vars"]["email"] == "a@b.com"
    assert loaded["vars"]["password"] == "***"
    assert loaded["vars"]["wrongPassword"] == "***"
    assert loaded["vars"]["emptyPass"] == ""

    # _run_thread writes masked meta.json while passing real plaintext vars to subprocess env
    run_id = "20261225-mask-test"
    rdir = tmp_path / run_id
    rdir.mkdir()
    dash_app.live[run_id] = {"lines": [], "done": False}
    captured_env = {}

    class _DummyProc:
        def __init__(self, cmd, cwd=None, env=None, stdout=None, stderr=None, text=None, bufsize=None):
            captured_env.update(env or {})
            self.stdout = iter(["ok\n"])

        def wait(self):
            return 0

    monkeypatch.setattr(dash_app.subprocess, "Popen", _DummyProc)
    try:
        req = dash_app.RunRequest(caps="web", tests=["tests/eval-ws/test_x.py::test_x"], code="TC-1")
        dash_app._run_thread(run_id, req, rdir, dict(sample), "eval-ws")
    finally:
        dash_app.live.pop(run_id, None)

    env_vars = json.loads(captured_env["TC_VARS"])
    assert env_vars["password"] == "secret"
    assert captured_env["TC_PASSWORD"] == "secret"
    assert captured_env["TC_WRONGPASSWORD"] == "bad"

    written_meta = json.loads((rdir / "meta.json").read_text())
    assert written_meta["vars"] == {
        "email": "a@b.com",
        "password": "***",
        "wrongPassword": "***",
        "emptyPass": "",
    }


def test_sanitize_paths_strips_host_paths_and_hostname():
    import secrets_crypto

    repo = Path("/Users/someone/dev/mahyrai-core")
    os_user = Path.home().name
    raw = (
        'workspace: /Users/someone/dev/mahyrai-core\n'
        'rootdir: /Users/someone/dev/mahyrai-core\n'
        'python: /Users/someone/dev/mahyrai-core/.venv/bin/python\n'
        'other: /Users/someone/secret/file.py\n'
        f'drwxr-xr-x@ 5 {os_user}  staff  160 Dec 28 18:25 .\n'
        '<testsuite name="pytest" hostname="my-macbook.local">'
    )
    cleaned = secrets_crypto.sanitize_paths(raw, repo)
    assert "someone" not in cleaned
    if len(os_user) >= 4:
        assert "drwxr-xr-x@ 5 mahyra  staff" in cleaned
    assert "my-macbook.local" not in cleaned
    assert "workspace: <workspace>" in cleaned
    assert "rootdir:" not in cleaned
    assert "python: python" in cleaned
    assert ".venv/bin/python" not in cleaned
    assert "other: ~/secret/file.py" in cleaned
    assert 'hostname="mahyrai-runner"' in cleaned


def test_sanitize_paths_strips_pytest_headers_venv_and_workspace_paths():
    import secrets_crypto

    repo = Path("/home/mahyr/projects/mahyrai-core")
    cwd = repo / "dashboard" / "ai_workspaces" / "dani-ws"
    raw = (
        "============================= test session starts ==============================\n"
        f"platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0 -- {cwd}/.venv/bin/python\n"
        "metadata: {'Python': '3.14.4', 'Platform': 'Linux-7.0.0-48-generic-x86_64-with-glibc2.43'}\n"
        f"rootdir: {cwd}\n"
        "plugins: html-4.2.0, anyio-4.16.0, metadata-3.1.1\n"
        "collected 1 item\n"
        ".venv/lib/python3.14/site-packages/playwright/sync_api/_generated.py:12869: in is_visible\n"
        "dashboard/ai_workspaces/dani-ws/tests/dani-ws/test_login.py:12: AssertionError\n"
        "[17:04:10] platform linux -- Python 3.14.4 -- /home/mahyr/.venv/bin/python\n"
    )
    # Match execute_tool order: session_cwd first, then root_dir
    cleaned = secrets_crypto.sanitize_paths(raw, cwd)
    cleaned = secrets_crypto.sanitize_paths(cleaned, repo)

    assert "/home/mahyr" not in cleaned
    assert "dashboard/ai_workspaces/" not in cleaned
    assert ".venv/bin/python" not in cleaned
    assert "site-packages/" not in cleaned
    assert "platform linux" not in cleaned
    assert "metadata:" not in cleaned
    assert "rootdir:" not in cleaned
    assert "plugins:" not in cleaned
    assert "glibc" not in cleaned
    assert "generic-x86_64" not in cleaned
    # Useful debugging signal remains intact
    assert "<pkg>/playwright/sync_api/_generated.py:12869: in is_visible" in cleaned
    assert "tests/dani-ws/test_login.py:12: AssertionError" in cleaned
    assert "collected 1 item" in cleaned

    # Frontend defense-in-depth in index.html
    html = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    assert "dashboard\\/ai_workspaces\\/" in html
    assert "site-packages\\/" in html
