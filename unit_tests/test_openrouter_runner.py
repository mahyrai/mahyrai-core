"""Unit tests for OpenRouter agent runner & provider routing (0 live tokens)."""
from __future__ import annotations

import json
from pathlib import Path

from dashboard import ai_harness, openrouter_runner as or_runner
from qa_harness.isolation import prepare_workspace_cwd


def test_resolve_provider(monkeypatch):
    monkeypatch.setenv("MAHYRAI_AI_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert ai_harness.resolve_provider() == "openrouter"

    monkeypatch.setenv("MAHYRAI_AI_PROVIDER", "agy")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    assert ai_harness.resolve_provider() == "agy"

    monkeypatch.setenv("MAHYRAI_AI_PROVIDER", "auto")
    assert ai_harness.resolve_provider() == "openrouter"

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert ai_harness.resolve_provider() == "agy"


def test_resolve_openrouter_model():
    assert or_runner.resolve_openrouter_model("gemini-4-hydrogen-low") == "google/gemini-2.5-flash-lite"
    assert or_runner.resolve_openrouter_model("gemini-4-hydrogen-high") == "google/gemini-3.1-flash-lite"
    assert or_runner.resolve_openrouter_model("gemini-4-carbon-medium") == "qwen/qwen3-coder-next"
    assert or_runner.resolve_openrouter_model("gemini-4-neon-low") == "google/gemini-2.5-pro-preview"
    assert or_runner.resolve_openrouter_model("claude-sonnet-5-5-high") == "anthropic/claude-sonnet-4.6"
    assert or_runner.resolve_openrouter_model("qwen/qwen3-coder-next") == "qwen/qwen3-coder-next"


def test_workspace_jail_and_scope_guard(tmp_path):
    (tmp_path / "tests" / "tenant-a").mkdir(parents=True)
    ws_cwd = prepare_workspace_cwd(tmp_path, "tenant-a")

    for bad_path in ("../secret.txt", ".env.dev", "AGENTS.md", "docs/tracker/HANDOFF.md"):
        out, is_err = or_runner.execute_tool(
            "read_file",
            {"path": bad_path},
            workspace_id="tenant-a",
            root_dir=tmp_path,
            session_cwd=ws_cwd,
        )
        assert is_err is True
        assert "blocked" in out.lower() or "outside" in out.lower()

    out, is_err = or_runner.execute_tool(
        "write_file",
        {"path": "outside.py", "content": "x = 1"},
        workspace_id="tenant-a",
        root_dir=tmp_path,
        session_cwd=ws_cwd,
    )
    assert is_err is True
    assert "scope guard" in out.lower() or "blocked" in out.lower()

    ok_out, ok_err = or_runner.execute_tool(
        "write_file",
        {"path": "tests/tenant-a/test_ok.py", "content": "def test_ok(): assert True\n"},
        workspace_id="tenant-a",
        root_dir=tmp_path,
        session_cwd=ws_cwd,
    )
    assert ok_err is False
    assert (tmp_path / "tests" / "tenant-a" / "test_ok.py").is_file()


def test_openrouter_tool_loop_and_events(tmp_path):
    sdir = tmp_path / "session"
    sdir.mkdir()
    (tmp_path / "tests" / "demo").mkdir(parents=True)
    ws_cwd = prepare_workspace_cwd(tmp_path, "demo")
    events: list[dict] = []

    calls = [
        {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "Creating test file.",
                    "tool_calls": [{
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "write_file",
                            "arguments": json.dumps({
                                "path": "tests/demo/test_sample.py",
                                "content": "def test_sample(): assert 1 + 1 == 2\n",
                            }),
                        },
                    }],
                }
            }],
            "usage": {"prompt_tokens": 200, "completion_tokens": 50, "total_tokens": 250, "cost": 0.001},
        },
        {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "Done creating test.",
                }
            }],
            "usage": {"prompt_tokens": 300, "completion_tokens": 20, "total_tokens": 320, "cost": 0.002},
        },
    ]

    def fake_call(messages, model, tools=None, api_key=None):
        return calls.pop(0)

    status, res, total_tok, cost_usd, turns, err = or_runner.run_openrouter_turn(
        sid="s1",
        sdir=sdir,
        system_ctx="sys",
        user_prompt="create test",
        model="gemini-4-hydrogen-low",
        resume=False,
        do_handoff=False,
        root_dir=tmp_path,
        session_cwd=ws_cwd,
        workspace_id="demo",
        buf={},
        emit=events.append,
        max_turns=5,
        max_tokens_per_turn=5000,
        llm_call=fake_call,
    )
    assert status == "done"
    assert err is None
    assert turns == 2
    assert total_tok == 570
    assert cost_usd == 0.003
    assert res["subtype"] == "success"
    assert res["usage"]["cost_usd"] == 0.003
    assert res["usage"]["total_tokens"] == 570
    assert res["usage"]["context_tokens"] == 320
    assert (tmp_path / "tests" / "demo" / "test_sample.py").is_file()
    assert any(e["type"] == "system" and e["subtype"] == "init" for e in events)
    assert any(e["type"] == "user" for e in events)
    assert (sdir / "openrouter_messages.json").is_file()


def test_openrouter_token_cap_cut(tmp_path):
    sdir = tmp_path / "session"
    sdir.mkdir()
    ws_cwd = tmp_path / "ws"
    ws_cwd.mkdir()
    events: list[dict] = []

    def fake_call(messages, model, tools=None, api_key=None):
        return {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "Trying tool",
                    "tool_calls": [{
                        "id": "call_cap",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": json.dumps({"path": "missing.py"})},
                    }],
                }
            }],
            "usage": {"prompt_tokens": 900, "completion_tokens": 200, "total_tokens": 1100, "cost": 0.005},
        }

    status, res, total_tok, cost_usd, turns, err = or_runner.run_openrouter_turn(
        sid="s_cap",
        sdir=sdir,
        system_ctx="sys",
        user_prompt="loop",
        model="gemini-4-hydrogen-low",
        resume=False,
        do_handoff=False,
        root_dir=tmp_path,
        session_cwd=ws_cwd,
        workspace_id="demo",
        buf={},
        emit=events.append,
        max_turns=10,
        max_tokens_per_turn=1000,
        llm_call=fake_call,
    )
    assert status == "cut"
    assert res["subtype"] == "cut"
    assert total_tok == 1100
    assert turns == 1
    assert "token cap" in (err or "").lower()


def test_openrouter_handoff_resets_history(tmp_path):
    sdir = tmp_path / "session"
    sdir.mkdir()
    ws_cwd = tmp_path / "ws"
    ws_cwd.mkdir()
    hist_file = sdir / "openrouter_messages.json"
    hist_file.write_text(json.dumps([
        {"role": "system", "content": "old"},
        {"role": "user", "content": "very old turn"},
        {"role": "assistant", "content": "very old reply"},
    ]))

    seen_prompts: list[list[dict]] = []

    def fake_call(messages, model, tools=None, api_key=None):
        seen_prompts.append(list(messages))
        return {
            "choices": [{"message": {"role": "assistant", "content": "fresh start"}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110, "cost": 0.0005},
        }

    status, _, _, _, _, _ = or_runner.run_openrouter_turn(
        sid="s_ho",
        sdir=sdir,
        system_ctx="new sys",
        user_prompt="new turn",
        model="gemini-4-hydrogen-low",
        resume=True,
        do_handoff=True,
        root_dir=tmp_path,
        session_cwd=ws_cwd,
        workspace_id="demo",
        buf={},
        emit=lambda _: None,
        max_turns=3,
        max_tokens_per_turn=5000,
        llm_call=fake_call,
    )
    assert status == "done"
    assert len(seen_prompts[0]) == 2
    assert "new sys" in seen_prompts[0][0]["content"]
    assert seen_prompts[0][1]["content"] == "new turn"


def test_provider_aware_cms_subscription_and_orchestrator(monkeypatch, tmp_path):
    import db as tc_db
    from dashboard import cms, orchestrator, subscription

    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "or_cms.db")
    monkeypatch.setenv("MAHYRAI_AI_PROVIDER", "openrouter")

    models = cms.list_models(include_disabled=True)
    ids = {m["id"] for m in models}
    assert ids == {
        "google/gemini-2.5-flash-lite",
        "google/gemini-3.1-flash-lite",
        "qwen/qwen3-coder-next",
        "google/gemini-2.5-pro-preview",
        "anthropic/claude-sonnet-4.6",
        "anthropic/claude-opus-4.6",
    }

    routes = orchestrator.get_role_routes()
    assert routes == {
        "explorer": "google/gemini-2.5-flash-lite",
        "runner": "google/gemini-2.5-flash-lite",
        "coder": "qwen/qwen3-coder-next",
        "debugger": "anthropic/claude-sonnet-4.6",
    }

    free_model, free_clamped = orchestrator.resolve_model_for_role("debugger", "free-ws")
    assert free_model == "google/gemini-2.5-flash-lite"
    assert free_clamped is True

    subscription.set_workspace_tier("pro-ws", "pro")
    pro_model, pro_clamped = orchestrator.resolve_model_for_role("debugger", "pro-ws")
    assert pro_model == "anthropic/claude-sonnet-4.6"
    assert pro_clamped is False

    # Switch back to agy mode -> returns legacy models & defaults
    monkeypatch.setenv("MAHYRAI_AI_PROVIDER", "agy")
    agy_ids = {m["id"] for m in cms.list_models(include_disabled=True)}
    assert "gemini-4-hydrogen-low" in agy_ids
    assert all("/" not in mid for mid in agy_ids)
    assert orchestrator.get_role_routes()["coder"] == "gemini-4-carbon-medium"


def test_draft_test_cases_tool_registers_draft(monkeypatch, tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    tmp_db = tmp_path / "draft_tool.db"
    monkeypatch.setenv("MAHYRAI_DB_PATH", str(tmp_db))

    out, is_err = or_runner.execute_tool(
        "draft_test_cases",
        {
            "items": [{
                "code": "OR-LOGIN-01",
                "module": "SauceDemo Web",
                "title": "Valid login",
                "pytest_path": "tests/test_saucedemo_login.py::test_login_valid",
                "priority": "high",
                "tags": ["smoke"],
                "steps": [{"action": "Open login page", "test_data": "https://www.saucedemo.com", "expected": "Login form visible"}],
                "vars": {"username": "standard_user", "password": "secret_sauce"},
            }]
        },
        workspace_id="default",
        root_dir=repo_root,
        session_cwd=repo_root,
    )
    assert is_err is False, out
    assert "OR-LOGIN-01" in out


def test_run_command_auto_prefixes_bare_tc_cli(monkeypatch, tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    monkeypatch.setenv("MAHYRAI_DB_PATH", str(tmp_path / "cli_prefix.db"))

    out, is_err = or_runner.execute_tool(
        "run_command",
        {"command": "qa_harness.tc_cli --help"},
        workspace_id="default",
        root_dir=repo_root,
        session_cwd=repo_root,
    )
    assert is_err is False, out
    assert "exit_code=0" in out
    assert "draft" in out


def test_draft_test_cases_auto_normalizes_workspace_pytest_path(monkeypatch, tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    tmp_db = tmp_path / "ws_norm.db"
    monkeypatch.setenv("MAHYRAI_DB_PATH", str(tmp_db))

    out, is_err = or_runner.execute_tool(
        "draft_test_cases",
        {
            "items": [{
                "code": "SL-LOGIN-01",
                "module": "SauceDemo Web",
                "title": "Valid login",
                "pytest_path": "tests/test_saucedemo_login.py::test_login_valid",
                "steps": [{"action": "Open login", "expected": "Visible"}],
                "vars": {"username": "standard_user"},
            }]
        },
        workspace_id="sandbox-enterprise",
        root_dir=repo_root,
        session_cwd=repo_root,
    )
    assert is_err is False, out
    import sqlite3
    conn = sqlite3.connect(str(tmp_db))
    row = conn.execute(
        "SELECT value FROM test_data WHERE key = 'pytest_path' AND workspace_id = 'sandbox-enterprise'"
    ).fetchone()
    conn.close()
    assert row is not None
    assert "tests/sandbox-enterprise/test_saucedemo_login.py::test_login_valid" in row[0]


def test_call_openrouter_retries_transient_502(monkeypatch):
    import io
    import urllib.error
    import urllib.request

    attempts = {"n": 0}
    monkeypatch.setattr(or_runner.time, "sleep", lambda _: None)

    class _FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return json.dumps({"choices": [{"message": {"role": "assistant", "content": "ok"}}]}).encode("utf-8")

    def fake_urlopen(req, timeout=90):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise urllib.error.HTTPError(
                req.full_url, 502, "Bad Gateway", None, io.BytesIO(b'{"error":"empty"}')
            )
        return _FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    data = or_runner.call_openrouter(
        [{"role": "user", "content": "hi"}],
        "google/gemini-2.5-flash-lite",
        api_key="sk-or-test",
    )
    assert attempts["n"] == 2
    assert data["choices"][0]["message"]["content"] == "ok"


def test_orchestrator_routes_indonesian_generate_to_coder(monkeypatch, tmp_path):
    import db as tc_db
    from dashboard import orchestrator, subscription

    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "or_id_route.db")
    monkeypatch.setenv("MAHYRAI_AI_PROVIDER", "openrouter")
    subscription.set_workspace_tier("pro-ws", "pro")

    p_create = "buatkan saya test automation pada web saucedemo"
    mode1, slices1 = orchestrator.classify_and_slice(p_create)
    assert mode1 == "single"
    assert slices1[0]["role"] == "coder"
    assert orchestrator.resolve_model_for_role(slices1[0]["role"], "pro-ws")[0] == "qwen/qwen3-coder-next"

    p_gen = "Draft TC berikut sudah di-approve: SL-LOGIN-01. Silakan lanjut Fase 3 & 4: tulis file test script sesuai pytest_path dan jalankan via sh run_tc.sh."
    mode2, slices2 = orchestrator.classify_and_slice(p_gen)
    assert mode2 == "single"
    assert slices2[0]["role"] == "coder"
    assert orchestrator.resolve_model_for_role(slices2[0]["role"], "pro-ws")[0] == "qwen/qwen3-coder-next"

    p_app = "Approve — silakan langsung daftarkan semua test case yang direkomendasikan ke sistem sebagai Draft TC menggunakan tool draft_test_cases."
    mode3, slices3 = orchestrator.classify_and_slice(p_app)
    assert mode3 == "single"
    assert slices3[0]["role"] == "coder"
    assert orchestrator.resolve_model_for_role(slices3[0]["role"], "pro-ws")[0] == "qwen/qwen3-coder-next"


def test_openrouter_retries_empty_response(monkeypatch, tmp_path):
    monkeypatch.setattr(or_runner.time, "sleep", lambda _: None)
    sdir = tmp_path / "s_empty"
    sdir.mkdir()
    ws_cwd = tmp_path / "ws"
    ws_cwd.mkdir()

    seq = [
        {"choices": [{"message": {"role": "assistant", "content": ""}}], "usage": {"total_tokens": 0, "cost": 0.0}},
        {"choices": [{"message": {"role": "assistant", "content": "Recovered!"}}], "usage": {"total_tokens": 50, "cost": 0.001}},
    ]
    status, res, tok, _, _, err = or_runner.run_openrouter_turn(
        sid="e1", sdir=sdir, system_ctx="sys", user_prompt="hi", model="qwen/qwen3-coder-next",
        resume=False, do_handoff=False, root_dir=tmp_path, session_cwd=ws_cwd,
        workspace_id="default", buf={}, emit=lambda _: None, llm_call=lambda *a, **k: seq.pop(0),
    )
    assert status == "done" and err is None and res["result"] == "Recovered!" and tok == 50

    status2, res2, _, _, _, err2 = or_runner.run_openrouter_turn(
        sid="e2", sdir=sdir, system_ctx="sys", user_prompt="hi", model="qwen/qwen3-coder-next",
        resume=False, do_handoff=False, root_dir=tmp_path, session_cwd=ws_cwd,
        workspace_id="default", buf={}, emit=lambda _: None,
        llm_call=lambda *a, **k: {"choices": [{"message": {"role": "assistant", "content": ""}}], "usage": {}},
    )
    assert status2 == "error"
    assert res2["subtype"] == "error"
    assert "empty response" in (err2 or "").lower()


def test_draft_test_cases_auto_camelcases_vars_keys(monkeypatch, tmp_path):
    import sqlite3

    repo_root = Path(__file__).resolve().parent.parent
    tmp_db = tmp_path / "camel_vars.db"
    monkeypatch.setenv("MAHYRAI_DB_PATH", str(tmp_db))

    out, is_err = or_runner.execute_tool(
        "draft_test_cases",
        {
            "items": [{
                "code": "SL-LOGIN-02",
                "module": "Web SauceDemo",
                "title": "Invalid login",
                "pytest_path": "tests/sandbox-enterprise/test_saucedemo_login.py::test_login_invalid",
                "steps": [{"action": "Open login", "expected": "Error shown"}],
                "vars": {"expected_error": "Epic sadface", "valid_username": "standard_user"},
            }]
        },
        workspace_id="sandbox-enterprise",
        root_dir=repo_root,
        session_cwd=repo_root,
    )
    assert is_err is False, out
    conn = sqlite3.connect(str(tmp_db))
    keys = {r[0] for r in conn.execute("SELECT key FROM test_vars WHERE workspace_id = 'sandbox-enterprise'").fetchall()}
    conn.close()
    assert keys == {"expectedError", "validUsername"}


def test_openrouter_tier_limits_and_credit_multiplier(monkeypatch, tmp_path):
    import db as tc_db
    from dashboard import subscription

    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "or_quota.db")
    monkeypatch.setenv("MAHYRAI_AI_PROVIDER", "openrouter")

    assert subscription.get_subscription("w-free")["tokens_limit"] == 1_000_000
    assert subscription.set_workspace_tier("w-bronze", "bronze")["tokens_limit"] == 15_000_000
    assert subscription.set_workspace_tier("w-pro", "pro")["tokens_limit"] == 60_000_000
    assert subscription.set_workspace_tier("w-ent", "enterprise")["tokens_limit"] == 200_000_000

    subscription.record_token_usage("w-pro", 1000, model="qwen/qwen3-coder-next")
    assert subscription.get_subscription("w-pro")["tokens_used"] == 1000
    subscription.record_token_usage("w-pro", 1000, model="anthropic/claude-sonnet-4.6")
    assert subscription.get_subscription("w-pro")["tokens_used"] == 9000


def test_run_test_tool_normalizes_path_and_executes(monkeypatch, tmp_path):
    captured = {}

    class _FakeCompleted:
        returncode = 0
        stdout = "2 passed in 3.2s"
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["cwd"] = kwargs.get("cwd")
        return _FakeCompleted()

    monkeypatch.setattr(or_runner.subprocess, "run", fake_run)
    out, is_err = or_runner.execute_tool(
        "run_test",
        {"pytest_path": "diag-ws/test_x.py::test_ok"},
        workspace_id="diag-ws",
        root_dir=tmp_path,
        session_cwd=tmp_path,
    )
    assert is_err is False
    assert "2 passed" in out
    assert captured["cmd"] == ["sh", "run_tc.sh", "web", "tests/diag-ws/test_x.py::test_ok"]
