"""Unit tests for CMS reporting policy per subscription tier."""
import json
from pathlib import Path

import pytest

import db as tc_db
from dashboard import cms, report_template
from tests import evidence, web_helpers


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    p = tmp_path / "test.db"
    monkeypatch.setattr(tc_db, "DB_PATH", p)
    tc_db.get_connection().close()
    return p


def test_default_reporting_policy_tiers(isolated_db):
    policy = cms.get_reporting_policy()
    assert policy["free"] == {"log": True, "screenshot": False, "video": False}
    assert policy["bronze"] == {"log": True, "screenshot": True, "video": False}
    assert policy["pro"] == {"log": True, "screenshot": True, "video": True}
    assert policy["enterprise"] == {"log": True, "screenshot": True, "video": True}


def test_set_and_resolve_workspace_reporting_policy(isolated_db):
    cms.upsert_workspace("ws-free", tier="free")
    cms.upsert_workspace("ws-bronze", tier="bronze")
    cms.upsert_workspace("ws-pro", tier="pro")

    assert cms.get_workspace_reporting_policy("ws-free") == {
        "tier": "free",
        "log": True,
        "screenshot": False,
        "video": False,
    }
    assert cms.get_workspace_reporting_policy("ws-bronze")["screenshot"] is True
    assert cms.get_workspace_reporting_policy("ws-bronze")["video"] is False
    assert cms.get_workspace_reporting_policy("ws-pro")["video"] is True

    # Base package features cannot be unchecked; extra features act as add-ons
    cms.set_reporting_policy({
        "free": {"log": False, "screenshot": True, "video": False},
        "bronze": {"log": False, "screenshot": False, "video": True},
    })
    assert cms.get_workspace_reporting_policy("ws-free")["log"] is True
    assert cms.get_workspace_reporting_policy("ws-free")["screenshot"] is True
    assert cms.get_workspace_reporting_policy("ws-bronze")["screenshot"] is True
    assert cms.get_workspace_reporting_policy("ws-bronze")["video"] is True


def test_build_run_report_html_respects_policy(tmp_path):
    run_dir = tmp_path / "run-1"
    ev_dir = run_dir / "evidence"
    ev_dir.mkdir(parents=True)
    (run_dir / "meta.json").write_text(json.dumps({"code": "TC-01", "status": "PASSED"}))
    (run_dir / "output.log").write_text("[TC] TC-01 | Expected: ok | Result: PASS\n")
    (ev_dir / "step1.png").write_bytes(b"png")
    (ev_dir / "rec.mp4").write_bytes(b"mp4")

    free_html = report_template.build_run_report_html(
        run_dir, policy={"log": True, "screenshot": False, "video": False}
    )
    assert "step1.png" not in free_html
    assert "rec.mp4" not in free_html
    assert "Video report tidak aktif pada tier ini." in free_html
    assert "Screenshot report tidak aktif pada tier ini." in free_html

    bronze_html = report_template.build_run_report_html(
        run_dir, policy={"log": True, "screenshot": True, "video": False}
    )
    assert "step1.png" in bronze_html
    assert "rec.mp4" not in bronze_html

    pro_html = report_template.build_run_report_html(
        run_dir, policy={"log": True, "screenshot": True, "video": True}
    )
    assert "step1.png" in pro_html
    assert "rec.mp4" in pro_html


def test_evidence_capture_env_toggles(tmp_path, monkeypatch):
    monkeypatch.setenv("MAHYRAI_EVIDENCE_SCREENSHOT", "0")
    monkeypatch.setattr(evidence, "EVIDENCE_DIR", tmp_path)
    assert evidence.snap(object(), "disabled_shot") is None

    monkeypatch.setenv("MAHYRAI_EVIDENCE_VIDEO", "0")
    dummy_webm = tmp_path / "a.webm"
    dummy_webm.write_bytes(b"webm")
    assert web_helpers.save_playwright_video(dummy_webm, tmp_path / "a.mp4") is False
