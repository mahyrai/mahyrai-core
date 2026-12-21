"""Unit tests for Super-User CMS (models, workspaces, system prompt)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db as tc_db  # noqa: E402
from dashboard import cms, subscription  # noqa: E402


def _setup_tmp_db(tmp_path, monkeypatch):
    tmp_db = tmp_path / "test_cms.db"
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_db)
    monkeypatch.setenv("WORKSPACE_ID", "default")


def test_cms_model_disable_and_tier_override(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    models = cms.list_models(include_disabled=True)
    assert len(models) >= 10

    # Initially gemini-4-hydrogen-low is free & enabled
    ok, code, _ = subscription.check_tier_access("default", "gemini-4-hydrogen-low", "low")
    assert ok is True and code == 200

    # CMS moves it to Pro -> Free workspace is blocked
    cms.update_model("gemini-4-hydrogen-low", required_tier="pro")
    ok, code, msg = subscription.check_tier_access("default", "gemini-4-hydrogen-low", "low")
    assert ok is False and code == 403 and "Pro tier" in msg

    # CMS disables it completely -> even Enterprise is blocked
    cms.upsert_workspace("default", tier="enterprise")
    cms.update_model("gemini-4-hydrogen-low", enabled=False)
    ok, code, msg = subscription.check_tier_access("default", "gemini-4-hydrogen-low", "low")
    assert ok is False and code == 403 and "disabled" in msg.lower()


def test_cms_workspace_upsert_and_prompt_setting(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    ws = cms.upsert_workspace("acme", name="Acme QA", tier="pro", tokens_limit=500_000)
    assert ws["id"] == "acme"
    assert ws["tier"] == "pro"
    assert ws["tokens_limit"] == 500_000

    subscription.record_token_usage("acme", 1200)
    ws2 = cms.upsert_workspace("acme", reset_usage=True)
    assert ws2["tokens_used"] == 0

    assert cms.get_system_prompt("DEFAULT") == "DEFAULT"
    cms.set_setting("system_prompt", "Custom Mahyra Prompt")
    assert cms.get_system_prompt("DEFAULT") == "Custom Mahyra Prompt"
    cms.set_setting("system_prompt", "")
    assert cms.get_system_prompt("DEFAULT") == "DEFAULT"
