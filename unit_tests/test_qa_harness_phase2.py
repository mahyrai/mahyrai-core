"""Unit tests for Core QA Harness Fase 2 (qa_harness.tc_cli and qa_harness.guard)."""
import json

import db
import qa_harness
import workspace_guard
from qa_harness import guard, tc_cli


def _use_ws(ws: str):
    return db.set_request_workspace(ws)


def test_tc_cli_draft_forces_draft_list_isolated_and_approve(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    # Single draft attempting to sneak status='active' must still be saved as 'draft'.
    tok = _use_ws("ws-a")
    try:
        rc = tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "WSA-WEB-001",
                "title": "Valid Login",
                "module": "Web Alpha",
                "status": "active",
                "priority": "critical",
                "tags": ["smoke", "auth"],
                "pytest_path": "tests/ws-a/test_alpha_login.py::test_login_valid",
                "vars": {"username": "alice"},
                "steps": [{"action": "Open /login", "test_data": "alice", "expected": "Home visible"}],
            }),
        ])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert out["registered"][0]["status"] == "draft"

        # Batch draft via JSON file
        batch_file = tmp_path / "batch.json"
        batch_file.write_text(json.dumps([
            {
                "code": "WSA-WEB-002",
                "title": "Bad Password",
                "module": "Web Alpha",
                "pytest_path": "tests/ws-a/test_alpha_login.py::test_bad_password",
            },
            {
                "code": "WSA-API-001",
                "title": "Health Check",
                "module": "API Alpha",
                "pytest_path": "tests/ws-a/test_alpha_api.py::test_health",
            },
        ]))
        assert tc_cli.main(["draft", "--file", str(batch_file)]) == 0
        batch_out = json.loads(capsys.readouterr().out)
        assert len(batch_out["registered"]) == 2
        assert all(r["status"] == "draft" for r in batch_out["registered"])
    finally:
        db.reset_request_workspace(tok)

    # Register a TC in ws-b and ensure strict isolation in list and approve.
    tok_b = _use_ws("ws-b")
    try:
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "WSB-WEB-001",
                "title": "Beta Home",
                "module": "Web Beta",
                "pytest_path": "tests/ws-b/test_beta_home.py::test_beta_home",
            }),
        ]) == 0
        capsys.readouterr()

        assert tc_cli.main(["list"]) == 0
        list_b = json.loads(capsys.readouterr().out)
        assert list_b["workspace_id"] == "ws-b"
        assert [t["code"] for t in list_b["test_cases"]] == ["WSB-WEB-001"]

        # Cross-workspace approve must fail loudly (exit 1).
        assert tc_cli.main(["approve", "WSA-WEB-001"]) == 1
        err_out = json.loads(capsys.readouterr().err)
        assert err_out["ok"] is False
        assert err_out["missing"][0]["code"] == "WSA-WEB-001"
    finally:
        db.reset_request_workspace(tok_b)

    # Approve inside ws-a succeeds and moves status draft -> active.
    tok_a = _use_ws("ws-a")
    try:
        assert tc_cli.main(["approve", "WSA-WEB-001", "WSA-WEB-002"]) == 0
        app_out = json.loads(capsys.readouterr().out)
        assert app_out["ok"] is True
        assert [a["code"] for a in app_out["approved"]] == ["WSA-WEB-001", "WSA-WEB-002"]

        assert tc_cli.main(["list"]) == 0
        list_a = json.loads(capsys.readouterr().out)
        statuses = {t["code"]: t["status"] for t in list_a["test_cases"]}
        assert statuses == {
            "WSA-WEB-001": "active",
            "WSA-WEB-002": "active",
            "WSA-API-001": "draft",
        }
        tc1 = next(t for t in list_a["test_cases"] if t["code"] == "WSA-WEB-001")
        assert tc1["priority"] == "critical"
        assert tc1["tags"] == ["smoke", "auth"]
    finally:
        db.reset_request_workspace(tok_a)


def test_tc_cli_draft_validation_rejects_bad_inputs(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    tok = _use_ws("eval-ws")
    try:
        # 1) Missing required fields
        assert tc_cli.main(["draft", "--json", json.dumps({"code": "EV-1", "title": "Only title"})]) == 1
        assert "required" in json.loads(capsys.readouterr().err)["error"]

        # 2) Foreign pytest_path outside tests/eval-ws/
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "EV-2",
                "title": "Leak",
                "module": "Web Eval",
                "pytest_path": "tests/test_saucedemo.py",
            }),
        ]) == 1
        assert "tests/eval-ws/" in json.loads(capsys.readouterr().err)["error"]

        # 3) Path traversal
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "EV-3",
                "title": "Traversal",
                "module": "Web Eval",
                "pytest_path": "tests/eval-ws/../default/test_leak.py",
            }),
        ]) == 1
        assert ".." in json.loads(capsys.readouterr().err)["error"]

        # 4) Underscore inside editable vars key
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "EV-4",
                "title": "Bad var",
                "module": "Web Eval",
                "pytest_path": "tests/eval-ws/test_eval.py::test_bad_var",
                "vars": {"user_name": "alice"},
            }),
        ]) == 1
        assert "must not contain '_'" in json.loads(capsys.readouterr().err)["error"]

        # 5) Single TC without ::test_<func> rejected
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "EV-5",
                "title": "Suite-style path",
                "module": "Web Eval",
                "pytest_path": "tests/eval-ws/test_eval.py",
            }),
        ]) == 1
        assert "test_<func>" in json.loads(capsys.readouterr().err)["error"]

        # 6) Missing/empty pytest_path rejected by tc_cli
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "EV-6",
                "title": "Missing path",
                "module": "Web Eval",
            }),
        ]) == 1
        assert "pytest_path" in json.loads(capsys.readouterr().err)["error"]

        # 7) Direct db.register_test_case() also rejects file-only path for single TC
        import pytest
        with pytest.raises(ValueError, match="test_<func>"):
            db.register_test_case(
                code="EV-7",
                title="Direct bypass attempt",
                module="Web Eval",
                pytest_path="tests/eval-ws/test_eval.py",
                workspace_id="eval-ws",
            )

        # All-or-nothing batch: if second item fails, first item must NOT be saved.
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps([
                {
                    "code": "EV-GOOD",
                    "title": "Good",
                    "module": "Web Eval",
                    "pytest_path": "tests/eval-ws/test_eval.py::test_good",
                },
                {
                    "code": "EV-BAD",
                    "title": "Bad",
                    "module": "Web Eval",
                    "pytest_path": "tests/other/test_bad.py::test_bad",
                },
            ]),
        ]) == 1
        capsys.readouterr()
        assert tc_cli.main(["list"]) == 0
        assert json.loads(capsys.readouterr().out)["count"] == 0

        # Suite TC (-SUITE-) MAY use a file-only pytest_path
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "EV-SUITE-001",
                "title": "Eval Suite",
                "module": "Web Eval",
                "pytest_path": "tests/eval-ws/test_eval.py",
            }),
        ]) == 0
        assert json.loads(capsys.readouterr().out)["ok"] is True
    finally:
        db.reset_request_workspace(tok)


def test_guard_and_workspace_guard_shim(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    tok = _use_ws("eval-ws")
    try:
        db.register_test_case(
            code="EV-WEB-001",
            title="Login",
            module="Web Eval",
            pytest_path="tests/eval-ws/test_login.py::test_login",
            status="draft",
        )
        ok, _ = qa_harness.check_run_permission("tests/eval-ws/test_login.py")
        assert ok is False
        assert guard.main(["guard", "tests/eval-ws/test_login.py"]) == 3
        assert workspace_guard.main(["workspace_guard.py", "tests/eval-ws/test_login.py"]) == 3

        db.approve_test_case("EV-WEB-001")
        ok2, _ = qa_harness.check_run_permission("tests/eval-ws/test_login.py")
        assert ok2 is True
        assert guard.main(["guard", "tests/eval-ws/test_login.py"]) == 0
        assert workspace_guard.main(["workspace_guard.py", "tests/eval-ws/test_login.py"]) == 0
    finally:
        db.reset_request_workspace(tok)


def test_tc_cli_reject_draft_only_and_isolated(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    db.register_test_case(
        code="WSA-DRAFT", title="Draft", module="Web Alpha",
        pytest_path="tests/ws-a/test_a.py::test_draft", status="draft", workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSA-ACTIVE", title="Active", module="Web Alpha",
        pytest_path="tests/ws-a/test_a.py::test_active", status="active", workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSB-DRAFT", title="Other Draft", module="Web Beta",
        pytest_path="tests/ws-b/test_b.py::test_other", status="draft", workspace_id="ws-b",
    )

    tok_a = _use_ws("ws-a")
    try:
        assert tc_cli.main(["reject", "WSA-DRAFT"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert out["rejected"][0]["status"] == "rejected"

        assert tc_cli.main(["list"]) == 0
        codes = [t["code"] for t in json.loads(capsys.readouterr().out)["test_cases"]]
        assert codes == ["WSA-ACTIVE"]

        # Active TC cannot be rejected via CLI
        assert tc_cli.main(["reject", "WSA-ACTIVE"]) == 1
        err_active = json.loads(capsys.readouterr().err)
        assert err_active["ok"] is False
        assert err_active["errors"][0]["code"] == "WSA-ACTIVE"

        # Cross-workspace draft cannot be rejected
        assert tc_cli.main(["reject", "WSB-DRAFT"]) == 1
        err_cross = json.loads(capsys.readouterr().err)
        assert err_cross["ok"] is False
        assert err_cross["errors"][0]["code"] == "WSB-DRAFT"
    finally:
        db.reset_request_workspace(tok_a)


def test_tc_cli_draft_accepts_test_vars_alias_and_reports_counts(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    tok = _use_ws("eval-ws")
    try:
        # 1) "test_vars" alias persists to SQLite test_vars and returns vars_count & steps_count.
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "MAHYRA-LOGIN-01",
                "title": "Valid Login",
                "module": "Web Mahyra Staging",
                "pytest_path": "tests/eval-ws/test_mahyrai_staging_login.py::test_mahyra_login_01",
                "test_vars": {
                    "email": "eval@mahyrai.local",
                    "url": "http://127.0.0.1:8001/login",
                },
                "steps": [{"action": "Open login", "expected": "Login form visible"}],
            }),
        ]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        reg = out["registered"][0]
        assert reg["vars_count"] == 2
        assert reg["steps_count"] == 1

        con = db.get_connection()
        try:
            rows = con.execute(
                "SELECT key, value FROM test_vars WHERE tc_id = ? AND workspace_id = ? ORDER BY key",
                (reg["id"], "eval-ws"),
            ).fetchall()
        finally:
            con.close()
        assert rows == [
            ("email", "eval@mahyrai.local"),
            ("url", "http://127.0.0.1:8001/login"),
        ]

        # 2) No-underscore rule is enforced on "test_vars" too.
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "MAHYRA-LOGIN-BADKEY",
                "title": "Bad Key",
                "module": "Web Mahyra Staging",
                "pytest_path": "tests/eval-ws/test_mahyrai_staging_login.py::test_bad_key",
                "test_vars": {"bad_key": "x"},
            }),
        ]) == 1
        err_key = json.loads(capsys.readouterr().err)
        assert err_key["ok"] is False
        assert "bad_key" in err_key["error"]

        # 3) Providing both "vars" and "test_vars" is rejected.
        assert tc_cli.main([
            "draft",
            "--json",
            json.dumps({
                "code": "MAHYRA-LOGIN-BOTH",
                "title": "Both Keys",
                "module": "Web Mahyra Staging",
                "pytest_path": "tests/eval-ws/test_mahyrai_staging_login.py::test_both_keys",
                "vars": {"email": "a@b.c"},
                "test_vars": {"url": "http://127.0.0.1:8001/login"},
            }),
        ]) == 1
        err_both = json.loads(capsys.readouterr().err)
        assert err_both["ok"] is False
        assert "not both" in err_both["error"]
    finally:
        db.reset_request_workspace(tok)
