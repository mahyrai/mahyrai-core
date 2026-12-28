"""Unit tests for QA Tracker Tahap B (/api/qa/tracker, /api/qa/notes CRUD, and UI markers)."""
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

import db
from dashboard import app as app_mod

ROOT = Path(__file__).resolve().parent.parent


def test_qa_tracker_summary_and_notes_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(app_mod, "RUNS", runs_dir)
    db.init_db()

    # Seed TCs in ws-a and ws-b
    db.register_test_case(
        code="WSA-1", title="Smoke Login", module="Web Alpha",
        pytest_path="tests/ws-a/test_login.py::test_ok",
        status="active", priority="critical", tags=["smoke", "auth"], workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSA-2", title="Bad Pass", module="Web Alpha",
        pytest_path="tests/ws-a/test_login.py::test_bad",
        status="draft", priority="high", tags=["negative"], workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSB-1", title="Beta Secret", module="Web Beta",
        pytest_path="tests/ws-b/test_beta.py::test_ok",
        status="active", priority="normal", tags=["smoke"], workspace_id="ws-b",
    )

    # Seed runs: 1 passed + 1 failed for ws-a, 1 passed for ws-b
    for name, ws, status in (
        ("20261225-010000-a1", "ws-a", "passed"),
        ("20261225-010100-a2", "ws-a", "failed"),
        ("20261225-010200-b1", "ws-b", "passed"),
    ):
        d = runs_dir / name
        d.mkdir()
        (d / "meta.json").write_text(json.dumps({"workspace_id": ws, "status": status}))

    # Seed note in ws-b
    tok_b = db.set_request_workspace("ws-b")
    try:
        nb = app_mod.create_qa_note({"summary": "Beta only bug", "category": "bug"})["note"]
    finally:
        db.reset_request_workspace(tok_b)

    tok_a = db.set_request_workspace("ws-a")
    try:
        na = app_mod.create_qa_note({
            "summary": "Wait for spinner before click",
            "module": "Web Alpha",
            "tc_code": "WSA-1",
            "category": "lesson",
        })["note"]

        # Reject invalid category and invalid status
        with pytest.raises(HTTPException) as exc_cat:
            app_mod.create_qa_note({"summary": "x", "category": "invalid"})
        assert exc_cat.value.status_code == 400

        with pytest.raises(HTTPException) as exc_st:
            app_mod.patch_qa_note(na["id"], {"status": "closed"})
        assert exc_st.value.status_code == 400

        data_a = app_mod.qa_tracker()
        assert data_a["workspace_id"] == "ws-a"
        s = data_a["summary"]
        assert s["total_tcs"] == 2
        assert s["active_tcs"] == 1
        assert s["draft_tcs"] == 1
        assert s["applications"] == 1
        assert s["by_priority"]["critical"] == 1
        assert s["by_priority"]["high"] == 1
        assert s["by_tag"] == {"smoke": 1, "auth": 1, "negative": 1}
        assert s["passed_runs"] == 1 and s["failed_runs"] == 1
        assert s["pass_rate"] == 50.0
        assert s["open_notes"] == 1
        assert [n["id"] for n in data_a["notes"]] == [na["id"]]

        # Cross-workspace patch/delete blocked with 404
        with pytest.raises(HTTPException) as exc_p:
            app_mod.patch_qa_note(nb["id"], {"status": "resolved"})
        assert exc_p.value.status_code == 404

        with pytest.raises(HTTPException) as exc_d:
            app_mod.remove_qa_note(nb["id"])
        assert exc_d.value.status_code == 404

        # Resolve own note and confirm open_notes drops to 0
        patched = app_mod.patch_qa_note(na["id"], {"status": "resolved"})
        assert patched["note"]["status"] == "resolved"
        assert app_mod.qa_tracker()["summary"]["open_notes"] == 0

        # Delete own note
        assert app_mod.remove_qa_note(na["id"]) == {"ok": True, "id": na["id"]}
        assert app_mod.qa_tracker()["notes"] == []
    finally:
        db.reset_request_workspace(tok_a)

    # Confirm ws-b note untouched
    assert [n["id"] for n in db.list_qa_notes(workspace_id="ws-b")] == [nb["id"]]


def test_index_html_has_qa_tracker_modal():
    html = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="qaTrackerBtn"' in html
    assert 'id="qaTrackerModal"' in html
    assert "/api/qa/tracker" in html
    assert "/api/qa/notes" in html
