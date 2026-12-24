"""Unit tests for Draft-gate, workspace isolation guard, and scenario version polling."""
import db
import workspace_guard
from dashboard import app as app_mod


def test_register_approve_and_workspace_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    # default workspace is always permitted
    ok, _ = db.run_permission("tests/test_saucedemo.py", workspace_id="default")
    assert ok is True

    # non-default workspace cannot run unregistered / foreign files
    ok, msg = db.run_permission("tests/test_saucedemo.py", workspace_id="azmi-ws")
    assert ok is False
    assert "GUARD" in msg

    # register draft TC in azmi-ws
    res = db.register_test_case(
        code="AZMI-WEB-001",
        title="Login Valid",
        module="web_azmi_app",
        steps=[{"action": "Open /login", "test_data": "", "expected": "Form visible"}],
        vars={"password": "secret"},
        pytest_path="tests/azmi-ws/test_azmi_login.py::test_login_valid",
        status="draft",
        workspace_id="azmi-ws",
    )
    assert res["status"] == "draft"
    assert res["workspace_id"] == "azmi-ws"

    # draft TC is still blocked by guard
    tok = db.set_request_workspace("azmi-ws")
    try:
        assert workspace_guard.main(["workspace_guard.py", "tests/azmi-ws/test_azmi_login.py"]) == 3
        db.approve_test_case("AZMI-WEB-001")
        assert workspace_guard.main(["workspace_guard.py", "tests/azmi-ws/test_azmi_login.py"]) == 0
    finally:
        db.reset_request_workspace(tok)


def test_scenarios_version_changes_on_tc_and_run_updates(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(app_mod, "RUNS", runs_dir)

    tok = db.set_request_workspace("azmi-ws")
    try:
        v0 = app_mod.scenarios_version()["v"]
        db.register_test_case(
            code="AZMI-API-001",
            title="Health Check",
            module="api_azmi",
            pytest_path="tests/azmi-ws/test_health.py::test_health",
            status="draft",
        )
        v1 = app_mod.scenarios_version()["v"]
        assert v1 != v0

        db.approve_test_case("AZMI-API-001")
        v2 = app_mod.scenarios_version()["v"]
        assert v2 != v1

        (runs_dir / "20261222-154000-abc123").mkdir()
        v3 = app_mod.scenarios_version()["v"]
        assert v3 != v2
    finally:
        db.reset_request_workspace(tok)


def test_passed_and_last_run_isolated_per_workspace(tmp_path, monkeypatch):
    import json
    runs_dir = tmp_path / "runs"
    r_def = runs_dir / "20261222-154100-def111"
    r_def.mkdir(parents=True)
    (r_def / "meta.json").write_text(json.dumps({"workspace_id": "default", "started": 1.0, "duration": 2.0}))
    (r_def / "result.xml").write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="tests.test_saucedemo" name="test_ok" time="1.0"/>'
        '</testsuite>'
    )
    monkeypatch.setattr(app_mod, "RUNS", runs_dir)

    assert "tests/test_saucedemo.py" in app_mod._passed_tc_paths("default")
    assert "tests/test_saucedemo.py" in app_mod._last_run_by_file("default")
    assert app_mod._passed_tc_paths("azmi-ws") == set()
    assert app_mod._last_run_by_file("azmi-ws") == {}
