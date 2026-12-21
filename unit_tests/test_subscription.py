"""Unit tests for subscription tier gating and token quota enforcement."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db as tc_db  # noqa: E402
from dashboard import subscription  # noqa: E402


def _setup_tmp_db(tmp_path, monkeypatch):
    tmp_db = tmp_path / "test_sub.db"
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_db)
    monkeypatch.setenv("WORKSPACE_ID", "ws-test")
    return "ws-test"


def test_default_free_tier_and_model_gating(tmp_path, monkeypatch):
    ws = _setup_tmp_db(tmp_path, monkeypatch)
    sub = subscription.get_subscription(ws)
    assert sub["tier"] == "free"
    assert sub["tokens_limit"] == 250_000
    assert sub["tokens_used"] == 0

    # Allowed on free
    ok, code, _ = subscription.check_tier_access(ws, "gemini-4-hydrogen-low", "low")
    assert ok is True and code == 200

    # Blocked model on free (requires Pro)
    ok, code, msg = subscription.check_tier_access(ws, "claude-sonnet-5-5-low", "low")
    assert ok is False and code == 403 and "Pro tier" in msg

    # Blocked effort on free
    ok, code, msg = subscription.check_tier_access(ws, "gemini-4-hydrogen-low", "high")
    assert ok is False and code == 403 and "Effort" in msg


def test_pro_and_enterprise_upgrades(tmp_path, monkeypatch):
    ws = _setup_tmp_db(tmp_path, monkeypatch)
    subscription.set_workspace_tier(ws, "pro")

    ok, code, _ = subscription.check_tier_access(ws, "claude-sonnet-5-5-medium", "high")
    assert ok is True and code == 200

    # Opus still locked on Pro
    ok, code, msg = subscription.check_tier_access(ws, "claude-opus-5-5-low", "low")
    assert ok is False and code == 403 and "Enterprise tier" in msg

    subscription.set_workspace_tier(ws, "enterprise")
    ok, code, _ = subscription.check_tier_access(ws, "claude-opus-5-5-high", "high")
    assert ok is True and code == 200


def test_token_quota_enforcement(tmp_path, monkeypatch):
    ws = _setup_tmp_db(tmp_path, monkeypatch)
    subscription.record_token_usage(ws, 250_000)

    ok, code, msg = subscription.check_tier_access(ws, "gemini-4-hydrogen-low", "low")
    assert ok is False and code == 429 and "quota exceeded" in msg.lower()

    # Upgrading to Pro lifts the quota
    sub = subscription.set_workspace_tier(ws, "pro")
    assert sub["tokens_limit"] == 10_000_000
    ok, code, _ = subscription.check_tier_access(ws, "gemini-4-hydrogen-low", "low")
    assert ok is True and code == 200


def test_bronze_tier_gating_and_limit(tmp_path, monkeypatch):
    ws = _setup_tmp_db(tmp_path, monkeypatch)
    sub = subscription.set_workspace_tier(ws, "bronze")
    assert sub["tier"] == "bronze"
    assert sub["tokens_limit"] == 2_000_000

    # Carbon & high effort allowed on Bronze
    ok, code, _ = subscription.check_tier_access(ws, "gemini-4-carbon-low", "high")
    assert ok is True and code == 200

    # Sonnet still requires Pro
    ok, code, msg = subscription.check_tier_access(ws, "claude-sonnet-5-5-low", "low")
    assert ok is False and code == 403 and "Pro tier" in msg
