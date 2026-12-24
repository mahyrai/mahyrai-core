"""Unit tests for CMS Tier Feature Entitlements."""
import pytest
from fastapi import HTTPException

import db as tc_db
from dashboard import app as dash_app
from dashboard import cms


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    p = tmp_path / "test.db"
    monkeypatch.setattr(tc_db, "DB_PATH", p)
    tc_db.get_connection().close()
    return p


def test_default_tier_entitlements(isolated_db):
    ent = cms.get_tier_entitlements()
    assert ent["free"]["platform_web"] is True
    assert ent["free"]["platform_api"] is False
    assert ent["free"]["troubleshoot_ai"] is False
    assert ent["free"]["email_report"] is False
    assert ent["free"]["max_users"] == 1

    assert ent["bronze"]["troubleshoot_ai"] is True
    assert ent["bronze"]["smart_orchestrator"] is False
    assert ent["pro"]["smart_orchestrator"] is True
    assert ent["enterprise"]["platform_mobile"] is True
    assert ent["enterprise"]["max_users"] == 0


def test_set_and_check_workspace_entitlements(isolated_db):
    cms.upsert_workspace("ws-free", tier="free")
    allowed, msg = cms.check_workspace_entitlement("ws-free", "email_report")
    assert allowed is False
    assert "Free tier" in msg

    cms.set_tier_entitlements({
        "free": {"platform_web": False, "email_report": True, "max_users": 3},
    })
    ent = cms.get_workspace_entitlements("ws-free")
    assert ent["platform_web"] is True  # base package locked
    assert ent["email_report"] is True  # add-on enabled
    assert ent["max_users"] == 3
    assert cms.check_workspace_entitlement("ws-free", "email_report") == (True, "")


def test_editable_test_vars_enforced_in_run_test_data(isolated_db, monkeypatch):
    cms.upsert_workspace("ws-free", tier="free")
    tok = tc_db.set_request_workspace("ws-free")
    try:
        req = dash_app.RunRequest(tests=["tests/x.py"], vars={"email": "a@b.com"})
        with pytest.raises(HTTPException) as exc:
            dash_app._run_test_data(req)
        assert exc.value.status_code == 403

        cms.set_tier_entitlements({"free": {"editable_test_vars": True}})
        assert dash_app._run_test_data(req) == {"email": "a@b.com"}
    finally:
        tc_db.reset_request_workspace(tok)
