"""Unit tests for QA Tracker Tahap A (qa_notes DB helpers, tc_cli note, workspace context)."""
import json

import pytest

import db
import qa_harness
from qa_harness import tc_cli


def test_qa_notes_crud_and_workspace_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    assert "qa_notes" in db.TENANT_TABLES

    n_a = db.add_qa_note(
        "Login button needs networkidle wait",
        module="Web Alpha",
        tc_code="WSA-LOGIN-01",
        category="lesson",
        workspace_id="ws-a",
    )
    n_b = db.add_qa_note(
        "Beta secret bug",
        module="Web Beta",
        category="bug",
        workspace_id="ws-b",
    )
    assert n_a["status"] == "open"
    assert n_a["workspace_id"] == "ws-a"

    assert [n["id"] for n in db.list_qa_notes(workspace_id="ws-a")] == [n_a["id"]]
    assert [n["id"] for n in db.list_qa_notes(workspace_id="ws-b")] == [n_b["id"]]

    # Cross-workspace update/delete must fail/no-op
    with pytest.raises(ValueError):
        db.update_qa_note_status(n_b["id"], "resolved", workspace_id="ws-a")
    assert db.delete_qa_note(n_b["id"], workspace_id="ws-a") is False

    # Invalid category / status rejected
    with pytest.raises(ValueError):
        db.add_qa_note("Bad cat", category="invalid", workspace_id="ws-a")
    with pytest.raises(ValueError):
        db.update_qa_note_status(n_a["id"], "closed", workspace_id="ws-a")

    # Resolve & delete within owning workspace
    resolved = db.update_qa_note_status(n_a["id"], "resolved", workspace_id="ws-a")
    assert resolved["status"] == "resolved"
    assert db.list_qa_notes(status="open", workspace_id="ws-a") == []
    assert [n["id"] for n in db.list_qa_notes(status="resolved", workspace_id="ws-a")] == [n_a["id"]]
    assert db.delete_qa_note(n_a["id"], workspace_id="ws-a") is True
    assert db.list_qa_notes(workspace_id="ws-a") == []


def test_tc_cli_note_add_and_list_isolated(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    tok_a = db.set_request_workspace("ws-a")
    try:
        assert tc_cli.main([
            "note", "add",
            "--summary", "Popup promo blocks checkout CTA",
            "--category", "bug",
            "--module", "Web Alpha",
            "--code", "WSA-CHK-01",
        ]) == 0
        out_add = json.loads(capsys.readouterr().out)
        assert out_add["ok"] is True
        assert out_add["note"]["workspace_id"] == "ws-a"
        assert out_add["note"]["category"] == "bug"

        assert tc_cli.main(["note", "list", "--status", "open", "--category", "bug"]) == 0
        out_list = json.loads(capsys.readouterr().out)
        assert out_list["count"] == 1
        assert out_list["notes"][0]["summary"] == "Popup promo blocks checkout CTA"
    finally:
        db.reset_request_workspace(tok_a)

    tok_b = db.set_request_workspace("ws-b")
    try:
        assert tc_cli.main(["note", "list"]) == 0
        out_b = json.loads(capsys.readouterr().out)
        assert out_b["workspace_id"] == "ws-b"
        assert out_b["count"] == 0
    finally:
        db.reset_request_workspace(tok_b)


def test_build_workspace_context_injects_only_open_own_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    db.add_qa_note("Open lesson for Alpha", module="Web Alpha", category="lesson", workspace_id="ws-a")
    resolved = db.add_qa_note("Old resolved bug", module="Web Alpha", category="bug", workspace_id="ws-a")
    db.update_qa_note_status(resolved["id"], "resolved", workspace_id="ws-a")
    db.add_qa_note("Secret Beta note", module="Web Beta", category="bug", workspace_id="ws-b")

    ctx_a = qa_harness.build_workspace_context("ws-a")
    assert "workspace QA notes (open):" in ctx_a
    assert "[lesson] Web Alpha: Open lesson for Alpha" in ctx_a
    assert "Old resolved bug" not in ctx_a
    assert "Secret Beta note" not in ctx_a

    # Workspace with no notes keeps compact output without notes header
    ctx_empty = qa_harness.build_workspace_context("ws-empty")
    assert "workspace QA notes" not in ctx_empty
