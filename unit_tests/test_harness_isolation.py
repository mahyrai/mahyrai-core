"""Unit tests for Tahap 2 Technical Harness (workspace cwd isolation & token metering/cap)."""
import io
import json

import qa_harness
from dashboard import ai_harness


def test_prepare_workspace_cwd_isolates_non_default(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# dev rules")
    (tmp_path / "docs" / "tracker").mkdir(parents=True)
    (tmp_path / "docs" / "tracker" / "HANDOFF.md").write_text("# handoff")
    (tmp_path / ".env").write_text("SECRET=1")
    (tmp_path / "db.py").write_text("")
    (tmp_path / "run_tc.sh").write_text("")
    (tmp_path / "qa_harness").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "web_helpers.py").write_text("")
    (tmp_path / "tests" / "test_saucedemo.py").write_text("")
    (tmp_path / "tests" / "other-ws").mkdir()
    (tmp_path / "tests" / "other-ws" / "test_secret.py").write_text("")

    # default keeps full repo root
    assert qa_harness.prepare_workspace_cwd(tmp_path, "default") == tmp_path

    # non-default gets isolated cwd without AGENTS.md, docs, .env, or foreign tests
    ws_cwd = qa_harness.prepare_workspace_cwd(tmp_path, "eval-ws")
    assert ws_cwd == tmp_path / "dashboard" / "ai_workspaces" / "eval-ws"
    assert (ws_cwd / "db.py").exists()
    assert (ws_cwd / "run_tc.sh").exists()
    assert (ws_cwd / "qa_harness").exists()
    assert (ws_cwd / "tests" / "web_helpers.py").exists()
    assert (ws_cwd / "tests" / "eval-ws").exists()

    assert not (ws_cwd / "AGENTS.md").exists()
    assert not (ws_cwd / "docs").exists()
    assert not (ws_cwd / ".env").exists()
    assert not (ws_cwd / "tests" / "test_saucedemo.py").exists()
    assert not (ws_cwd / "tests" / "other-ws").exists()

    # writing inside isolated tests/eval-ws/ lands in repo tests/eval-ws/
    (ws_cwd / "tests" / "eval-ws" / "test_login.py").write_text("def test_ok(): pass\n")
    assert (tmp_path / "tests" / "eval-ws" / "test_login.py").is_file()


def test_extract_usage_tokens_and_token_cap_records_on_cut(tmp_path, monkeypatch):
    assert ai_harness._extract_usage_tokens({"step_update": {"usage": {"total_tokens": 1200}}}) == 1200
    assert ai_harness._extract_usage_tokens({"result": {"usage": {"input_tokens": 300, "output_tokens": 250}}}) == 550
    assert ai_harness._extract_usage_tokens({"event": "init"}) == 0

    recorded = []
    monkeypatch.setattr(ai_harness.subscription, "record_token_usage", lambda ws, tok: recorded.append((ws, tok)))
    monkeypatch.setattr(ai_harness.cms, "get_system_prompt", lambda d: "sys")
    monkeypatch.setattr(ai_harness, "build_workspace_context", lambda ws: "")
    monkeypatch.setattr(ai_harness, "AI_MAX_TOKENS_PER_TURN", 1000)

    killed = []
    monkeypatch.setattr(ai_harness, "_kill_proc_tree", lambda proc, sig: killed.append(sig))

    sdir = tmp_path / "sess"
    sdir.mkdir()
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (sdir / "meta.json").write_text(json.dumps({"id": "s1", "workspace_id": "eval-ws", "status": "running"}))

    stream_lines = "\n".join([
        json.dumps({"event": "init", "conversation_id": "c1"}),
        json.dumps({"event": "step_update", "step_update": {"step_index": 1, "step_type": "agent_response", "state": "ACTIVE", "text_delta": "hi", "usage": {"total_tokens": 1500}}}),
        json.dumps({"event": "step_update", "step_update": {"step_index": 2, "step_type": "agent_response", "state": "ACTIVE", "text_delta": "more"}}),
    ]) + "\n"

    captured_popen = {}

    class FakeProc:
        def __init__(self, cmd, **kwargs):
            captured_popen["cwd"] = kwargs.get("cwd")
            captured_popen["env"] = kwargs.get("env")
            self.pid = 99999
            self.stdout = io.StringIO(stream_lines)
            self.returncode = -9

        def wait(self, timeout=None):
            return self.returncode

        def poll(self):
            return self.returncode

    monkeypatch.setattr(ai_harness.subprocess, "Popen", FakeProc)
    ai_live = {"s1": {"lines": [], "done": False}}

    ai_harness.run_session(
        sid="s1",
        prompt="hello",
        sdir=sdir,
        resume=None,
        media=[],
        model="gemini-4-hydrogen-medium",
        effort=None,
        root_dir=tmp_path,
        media_dir=media_dir,
        workspace_id="eval-ws",
        ai_live=ai_live,
    )

    assert captured_popen["cwd"] == tmp_path / "dashboard" / "ai_workspaces" / "eval-ws"
    assert killed, "Expected process tree kill when token cap exceeded"
    assert recorded == [("eval-ws", 1500)]
    meta = json.loads((sdir / "meta.json").read_text())
    assert meta["status"] == "cut"
    assert meta["total_tokens"] == 1500
    assert ai_live["s1"]["done"] is True


def test_dockerfile_and_compose_contract():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "USER mahyra" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "INSTALL_PLAYWRIGHT" in dockerfile
    assert "uvicorn dashboard.app:app" in dockerfile

    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "staging:" in compose
    assert "production:" in compose
    assert "8001:8001" in compose
    assert "8000:8000" in compose
    assert "./data:/app/data" in compose
    assert "./dashboard/runs:/app/dashboard/runs" in compose
    assert ".env.staging" in compose
    assert ".env.production" in compose
