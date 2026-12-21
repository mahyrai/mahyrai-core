"""Unit tests for Tier-Aware Orchestrator & Model Router."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db as tc_db  # noqa: E402
from dashboard import cms, orchestrator  # noqa: E402


def _setup_tmp_db(tmp_path, monkeypatch):
    tmp_db = tmp_path / "test_orch.db"
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_db)
    monkeypatch.setenv("WORKSPACE_ID", "default")


def test_single_vs_orchestrated_slicing():
    mode1, slices1 = orchestrator.classify_and_slice("what is my current tier?")
    assert mode1 == "single"
    assert slices1[0]["role"] == "explorer"

    mode2, slices2 = orchestrator.classify_and_slice("please debug why login failed")
    assert mode2 == "single"
    assert slices2[0]["role"] == "debugger"

    mode3, slices3 = orchestrator.classify_and_slice("create web and api and db test suite and run report")
    assert mode3 == "orchestrated"
    roles = [s["role"] for s in slices3]
    assert roles[0] == "explorer"
    assert roles.count("coder") == 3
    assert roles[-1] == "runner"


def test_tier_clamping_per_role(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)

    # Free tier -> debugger (claude-sonnet-5-5-medium) clamps down to hydrogen-medium
    cms.upsert_workspace("ws-free", tier="free")
    plan_free = orchestrator.build_route_plan("debug login timeout", "ws-free")
    assert plan_free["primary_role"] == "debugger"
    assert plan_free["primary_model"] == "gemini-4-hydrogen-medium"
    assert plan_free["clamped"] is True

    # Bronze tier -> debugger clamps down to carbon-medium
    cms.upsert_workspace("ws-bronze", tier="bronze")
    plan_bronze = orchestrator.build_route_plan("debug login timeout", "ws-bronze")
    assert plan_bronze["primary_model"] == "gemini-4-carbon-medium"
    assert plan_bronze["clamped"] is True

    # Pro tier -> debugger gets full claude-sonnet-5-5-medium
    cms.upsert_workspace("ws-pro", tier="pro")
    plan_pro = orchestrator.build_route_plan("debug login timeout", "ws-pro")
    assert plan_pro["primary_model"] == "claude-sonnet-5-5-medium"
    assert plan_pro["clamped"] is False


def test_cms_role_routes_override(tmp_path, monkeypatch):
    _setup_tmp_db(tmp_path, monkeypatch)
    cms.upsert_workspace("ws-pro", tier="pro")
    orchestrator.set_role_routes({"explorer": "gemini-4-carbon-low"})
    plan = orchestrator.build_route_plan("show me the status", "ws-pro")
    assert plan["primary_role"] == "explorer"
    assert plan["primary_model"] == "gemini-4-carbon-low"
