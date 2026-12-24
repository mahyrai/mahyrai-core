"""Unit tests for workspace custom SMTP settings and ACK smtp_mode validation."""
import pytest
from fastapi import HTTPException

import db
from dashboard import app as app_mod


def test_workspace_smtp_crud_and_password_preserve(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    assert db.get_workspace_smtp("ws-a") is None

    saved = db.set_workspace_smtp("smtp.example.com", 587, "qa@example.com", "ab cd ef gh", workspace_id="ws-a")
    assert saved["host"] == "smtp.example.com"
    assert saved["port"] == 587
    assert saved["username"] == "qa@example.com"
    assert saved["password"] == "abcdefgh"

    # Updating without password preserves existing password
    updated = db.set_workspace_smtp("smtp2.example.com", 465, "qa2@example.com", "", workspace_id="ws-a")
    assert updated["host"] == "smtp2.example.com"
    assert updated["port"] == 465
    assert updated["password"] == "abcdefgh"

    # Workspace isolation
    assert db.get_workspace_smtp("ws-b") is None


def test_api_smtp_endpoints_and_custom_ack_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    runs_dir = tmp_path / "runs"
    (runs_dir / "run_123").mkdir(parents=True)
    monkeypatch.setattr(app_mod, "RUNS", runs_dir)
    monkeypatch.setattr(app_mod.cms, "check_workspace_entitlement", lambda ws, feat: (True, ""))

    monkeypatch.delenv("SMTP_DEFAULT_TO", raising=False)
    r0 = app_mod.api_get_smtp()
    assert r0["configured"] is False
    assert r0["default_to"] == ""

    # Missing recipients without SMTP_DEFAULT_TO raises HTTPException 400
    with pytest.raises(HTTPException) as exc_rec:
        app_mod.send_run_ack("run_123", {"smtp_mode": "mahyrai"})
    assert exc_rec.value.status_code == 400

    # Custom ACK without configured SMTP raises HTTPException 400
    with pytest.raises(HTTPException) as exc_info:
        app_mod.send_run_ack("run_123", {"smtp_mode": "custom", "recipients": ["a@b.com"]})
    assert exc_info.value.status_code == 400

    # Save custom SMTP via api_put_smtp
    r_put = app_mod.api_put_smtp({
        "host": "smtp.gmail.com",
        "port": 465,
        "username": "sender@company.com",
        "password": "my secret pass",
    })
    assert r_put["configured"] is True

    # api_get_smtp masks password
    r_get = app_mod.api_get_smtp()
    assert r_get["configured"] is True
    assert r_get["username"] == "sender@company.com"
    assert r_get["has_password"] is True
    assert "password" not in r_get


def test_run_test_data_superadmin_and_unmodified_vars_on_free_tier(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    with db.get_connection() as con:
        con.execute(
            "INSERT INTO test_cases (id, code, title, module, workspace_id) VALUES (1, 'SAUCE-WEB-001', 'Login', 'Web SauceDemo', 'default')"
        )
        con.execute(
            "INSERT INTO test_vars (tc_id, key, value, workspace_id) VALUES (1, 'username', 'standard_user', 'default')"
        )
        con.commit()

    # Unmodified vars from UI should succeed even on Free tier
    req_same = app_mod.RunRequest(caps="web", tests=["tests/test_saucedemo.py"], code="SAUCE-WEB-001", vars={"username": "standard_user"})
    assert app_mod._run_test_data(req_same, is_superadmin=False) == {"username": "standard_user"}

    # Modified vars on Free tier by non-superadmin should raise 403
    req_mod = app_mod.RunRequest(caps="web", tests=["tests/test_saucedemo.py"], code="SAUCE-WEB-001", vars={"username": "other_user"})
    with pytest.raises(HTTPException) as exc_info:
        app_mod._run_test_data(req_mod, is_superadmin=False)
    assert exc_info.value.status_code == 403

    # Superadmin bypasses editable_test_vars gate even on Free tier
    assert app_mod._run_test_data(req_mod, is_superadmin=True) == {"username": "other_user"}
