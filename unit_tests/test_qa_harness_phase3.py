"""Unit tests for Core QA Harness Fase 3 (approve endpoint & UI wiring)."""
from pathlib import Path

import pytest
from fastapi import HTTPException

import db
import qa_harness
from dashboard import app as app_mod

ROOT = Path(__file__).resolve().parent.parent


def test_approve_scenario_endpoint_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    db.register_test_case(
        code="WSA-WEB-001",
        title="Alpha Login",
        module="Web Alpha",
        pytest_path="tests/ws-a/test_alpha_login.py::test_alpha_login",
        status="draft",
        workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSB-WEB-001",
        title="Beta Login",
        module="Web Beta",
        pytest_path="tests/ws-b/test_beta_login.py::test_beta_login",
        status="draft",
        workspace_id="ws-b",
    )

    tok_a = db.set_request_workspace("ws-a")
    try:
        # Before approval, guard blocks ws-a's draft TC.
        ok_before, _ = qa_harness.check_run_permission("tests/ws-a/test_alpha_login.py")
        assert ok_before is False

        # Approving own draft TC succeeds and unblocks guard.
        res = app_mod.approve_scenario("WSA-WEB-001")
        assert res == {
            "ok": True,
            "code": "WSA-WEB-001",
            "workspace_id": "ws-a",
            "status": "active",
        }
        ok_after, _ = qa_harness.check_run_permission("tests/ws-a/test_alpha_login.py")
        assert ok_after is True

        # Cross-workspace approve must return 404 and leave ws-b TC as draft.
        with pytest.raises(HTTPException) as exc_cross:
            app_mod.approve_scenario("WSB-WEB-001")
        assert exc_cross.value.status_code == 404

        # Nonexistent code returns 404.
        with pytest.raises(HTTPException) as exc_missing:
            app_mod.approve_scenario("NO-SUCH-CODE")
        assert exc_missing.value.status_code == 404
    finally:
        db.reset_request_workspace(tok_a)

    # Confirm ws-b TC remained draft.
    con = db.get_connection()
    try:
        status_b = con.execute(
            "SELECT status FROM test_cases WHERE workspace_id = 'ws-b' AND code = 'WSB-WEB-001'"
        ).fetchone()[0]
        assert status_b == "draft"
    finally:
        con.close()


def test_reject_scenario_endpoint_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    db.register_test_case(
        code="WSA-DRAFT-DEL",
        title="Draft to Reject",
        module="Web Alpha",
        steps=[{"action": "Open /", "test_data": "", "expected": "OK"}],
        vars={"user": "alice"},
        pytest_path="tests/ws-a/test_alpha_del.py::test_alpha_del",
        status="draft",
        workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSA-ACTIVE-KEEP",
        title="Already Active",
        module="Web Alpha",
        pytest_path="tests/ws-a/test_alpha_keep.py::test_alpha_keep",
        status="active",
        workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSB-DRAFT-KEEP",
        title="Other Workspace Draft",
        module="Web Beta",
        pytest_path="tests/ws-b/test_beta_keep.py::test_beta_keep",
        status="draft",
        workspace_id="ws-b",
    )

    tok_a = db.set_request_workspace("ws-a")
    try:
        res = app_mod.reject_scenario("WSA-DRAFT-DEL")
        assert res == {
            "ok": True,
            "code": "WSA-DRAFT-DEL",
            "workspace_id": "ws-a",
            "status": "rejected",
        }
        with pytest.raises(HTTPException) as exc_active:
            app_mod.reject_scenario("WSA-ACTIVE-KEEP")
        assert exc_active.value.status_code == 409

        with pytest.raises(HTTPException) as exc_cross:
            app_mod.reject_scenario("WSB-DRAFT-KEEP")
        assert exc_cross.value.status_code == 404
    finally:
        db.reset_request_workspace(tok_a)

    con = db.get_connection()
    try:
        assert con.execute("SELECT COUNT(*) FROM test_cases WHERE code='WSA-DRAFT-DEL'").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM test_cases WHERE code='WSA-ACTIVE-KEEP'").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM test_cases WHERE code='WSB-DRAFT-KEEP'").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM test_steps WHERE workspace_id='ws-a'").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM test_vars WHERE workspace_id='ws-a'").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM test_data WHERE workspace_id='ws-a' AND key='pytest_path'").fetchone()[0] == 1
    finally:
        con.close()


def test_list_scenarios_reports_script_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(app_mod, "ROOT", tmp_path)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(app_mod, "RUNS", runs_dir)
    db.init_db()

    db.register_test_case(
        code="WSA-WEB-SCRIPT-1",
        title="Script Check 1",
        module="Web Alpha",
        pytest_path="tests/ws-a/test_sample.py::test_ok",
        status="active",
        workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSA-WEB-SCRIPT-2",
        title="Script Check 2",
        module="Web Alpha",
        pytest_path="tests/ws-a/test_sample.py::test_missing",
        status="active",
        workspace_id="ws-a",
    )

    tok = db.set_request_workspace("ws-a")
    try:
        before = {s["code"]: s["script_exists"] for s in app_mod.list_scenarios()["scenarios"]}
        assert before == {"WSA-WEB-SCRIPT-1": False, "WSA-WEB-SCRIPT-2": False}

        script_file = tmp_path / "tests" / "ws-a" / "test_sample.py"
        script_file.parent.mkdir(parents=True, exist_ok=True)
        script_file.write_text("def test_ok(): pass\n", encoding="utf-8")

        partial = {s["code"]: s["script_exists"] for s in app_mod.list_scenarios()["scenarios"]}
        assert partial == {"WSA-WEB-SCRIPT-1": True, "WSA-WEB-SCRIPT-2": False}

        script_file.write_text("def test_ok(): pass\ndef test_missing(): pass\n", encoding="utf-8")
        full = {s["code"]: s["script_exists"] for s in app_mod.list_scenarios()["scenarios"]}
        assert full == {"WSA-WEB-SCRIPT-1": True, "WSA-WEB-SCRIPT-2": True}
    finally:
        db.reset_request_workspace(tok)


def test_create_scenario_endpoint_validation_and_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(app_mod, "ROOT", tmp_path)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(app_mod, "RUNS", runs_dir)
    db.init_db()

    tok = db.set_request_workspace("ws-a")
    try:
        res = app_mod.create_scenario({
            "code": "WSA-WEB-NEW",
            "title": "Empty username validation",
            "module": "Web Alpha",
            "priority": "high",
            "tags": "smoke, negative, Smoke",
            "description": "Fokus cek validasi form",
            "attachments": [{"stored": "abc_prd.pdf", "name": "prd.pdf"}],
            "pytest_path": "tests/ws-a/test_alpha_login.py::test_empty_username",
            "steps": [{"action": "Leave username blank", "expected": "Error shown"}],
            "vars": {"password": "secret"},
            "status": "draft",
        })
        assert res["ok"] is True
        assert res["workspace_id"] == "ws-a"
        assert res["status"] == "draft"
        scns = app_mod.list_scenarios()["scenarios"]
        created = next(s for s in scns if s["code"] == "WSA-WEB-NEW")
        assert created["script_exists"] is False
        assert created["priority"] == "high"
        assert created["tags"] == ["smoke", "negative"]
        assert created["description"] == "Fokus cek validasi form"
        assert created["attachments"] == [{"stored": "abc_prd.pdf", "name": "prd.pdf"}]

        # Foreign pytest_path rejected
        with pytest.raises(HTTPException) as exc_foreign:
            app_mod.create_scenario({
                "code": "WSA-BAD-1", "title": "Bad", "module": "Web Alpha",
                "pytest_path": "tests/test_saucedemo.py",
            })
        assert exc_foreign.value.status_code == 400

        # Path traversal rejected
        with pytest.raises(HTTPException) as exc_trav:
            app_mod.create_scenario({
                "code": "WSA-BAD-2", "title": "Bad", "module": "Web Alpha",
                "pytest_path": "tests/ws-a/../default/x.py",
            })
        assert exc_trav.value.status_code == 400

        # Underscore in editable var key rejected
        with pytest.raises(HTTPException) as exc_var:
            app_mod.create_scenario({
                "code": "WSA-BAD-3", "title": "Bad", "module": "Web Alpha",
                "pytest_path": "tests/ws-a/test_alpha_login.py::test_x",
                "vars": {"bad_key": "1"},
            })
        assert exc_var.value.status_code == 400

        # File-only pytest_path for single TC rejected
        with pytest.raises(HTTPException) as exc_nofunc:
            app_mod.create_scenario({
                "code": "WSA-BAD-4", "title": "Bad no func", "module": "Web Alpha",
                "pytest_path": "tests/ws-a/test_alpha_login.py",
            })
        assert exc_nofunc.value.status_code == 400
    finally:
        db.reset_request_workspace(tok)


def test_index_html_has_approve_button_and_endpoint():
    from dashboard import ai_harness

    for ext in (".mp4", ".mov", ".webm", ".pdf", ".docx", ".xlsx", ".md", ".pptx"):
        assert ext in ai_harness.MEDIA_EXTS, f"Missing media ext: {ext}"
    assert ai_harness.MEDIA_MAX >= 50 * 1024 * 1024

    html = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    assert ".row-approve" in html
    assert ".row-revise" in html
    assert ".row-reject" in html
    assert ".row-gen" in html
    assert "script_exists" in html
    assert "triggerAiGenerateScript" in html
    assert "addTcModal" in html
    assert "addTcPriority" in html
    assert "addTcTags" in html
    assert "addTcCommand" in html
    assert "addTcFiles" in html
    assert "addtc-close-btn" in html
    assert "storedMedia" in html
    assert ".tc-tag" in html
    assert "add-tc-btn" in html
    assert 'id="addTcSave"' in html
    assert "slugTestFunc(code" in html
    assert "reject-all-btn" in html
    assert "generate-all-btn" in html
    assert "Generate All (" in html
    assert "method: 'DELETE'" in html
    assert "/approve" in html
    assert "DRAFT</span>" in html
    assert "knownDraftCodes" in html
    assert "approve-all-btn" in html
    assert "Approve All Drafts" in html
