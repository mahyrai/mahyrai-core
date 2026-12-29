"""Unit tests for Rista UX suite: /compact slash autocomplete, read-only script viewer, and workspace secrets."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

import db as tc_db
from dashboard import app as dash_app


def test_workspace_vars_encrypt_isolate_and_merge(monkeypatch, tmp_path):
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "ws_vars.db")
    monkeypatch.setenv("MAHYRAI_DATA_DIR", str(tmp_path / "keys"))

    tc_db.set_workspace_var("BASE_URL", "https://rista.example.com", is_secret=False, workspace_id="rista-ws")
    saved_secret = tc_db.set_workspace_var("TEST_PASSWORD", "super-secret-pw", is_secret=False, workspace_id="rista-ws")
    assert saved_secret["is_secret"] is True
    assert saved_secret["value"] == "••••••••"

    # Stored encrypted at rest in SQLite
    con = tc_db.get_connection()
    raw = con.execute(
        "SELECT value FROM workspace_vars WHERE workspace_id = 'rista-ws' AND key = 'TEST_PASSWORD'"
    ).fetchone()[0]
    con.close()
    assert raw.startswith("enc:v1:")
    assert "super-secret-pw" not in raw

    # Cross-workspace isolation
    assert tc_db.list_workspace_vars("furqon-ws") == []
    assert tc_db.delete_workspace_var("BASE_URL", workspace_id="furqon-ws") is False

    # API returns masked values inside active workspace
    tok = tc_db.set_request_workspace("rista-ws")
    try:
        res = dash_app.api_list_workspace_vars()
        by_key = {v["key"]: v for v in res["vars"]}
        assert by_key["BASE_URL"]["value"] == "https://rista.example.com"
        assert by_key["TEST_PASSWORD"]["value"] == "••••••••"

        # Register TC overriding BASE_URL while inheriting TEST_PASSWORD
        tc_db.register_test_case(
            code="TC-RST-01",
            title="Login check",
            module="Web Rista",
            pytest_path="tests/rista-ws/test_login.py::test_login",
            vars={"BASE_URL": "https://override.example.com"},
            workspace_id="rista-ws",
        )
        merged = tc_db.vars_for_run(code="TC-RST-01")
        assert merged["BASE_URL"] == "https://override.example.com"
        assert merged["TEST_PASSWORD"] == "super-secret-pw"

        # Empty code still returns workspace vars
        base_only = tc_db.vars_for_run()
        assert base_only["BASE_URL"] == "https://rista.example.com"
        assert base_only["TEST_PASSWORD"] == "super-secret-pw"

        assert dash_app.api_delete_workspace_var("BASE_URL")["ok"] is True
        with pytest.raises(HTTPException) as exc:
            dash_app.api_delete_workspace_var("BASE_URL")
        assert exc.value.status_code == 404
    finally:
        tc_db.reset_request_workspace(tok)

    with pytest.raises(ValueError):
        tc_db.set_workspace_var("1INVALID", "x", workspace_id="rista-ws")


def test_script_viewer_path_jail_and_isolation(monkeypatch, tmp_path):
    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "script_view.db")
    monkeypatch.setattr(dash_app, "ROOT", tmp_path)

    ws_dir = tmp_path / "tests" / "rista-ws"
    other_dir = tmp_path / "tests" / "furqon-ws"
    ws_dir.mkdir(parents=True)
    other_dir.mkdir(parents=True)
    (ws_dir / "test_login.py").write_text("def test_login():\n    assert True\n", encoding="utf-8")
    (other_dir / "test_secret.py").write_text("def test_secret():\n    assert True\n", encoding="utf-8")

    tc_db.register_test_case(
        code="TC-OK-01",
        title="Own script",
        module="Web Rista",
        pytest_path="tests/rista-ws/test_login.py::test_login",
        workspace_id="rista-ws",
    )
    tc_db.register_test_case(
        code="TC-BAD-CROSS",
        title="Foreign script",
        module="Web Rista",
        pytest_path="tests/furqon-ws/test_secret.py::test_secret",
        workspace_id="rista-ws",
    )
    tc_db.register_test_case(
        code="TC-BAD-TRAV",
        title="Traversal",
        module="Web Rista",
        pytest_path="tests/rista-ws/../../secret.py::test_x",
        workspace_id="rista-ws",
    )
    tc_db.register_test_case(
        code="TC-MISS-01",
        title="Missing file",
        module="Web Rista",
        pytest_path="tests/rista-ws/test_missing.py::test_missing",
        workspace_id="rista-ws",
    )

    tok = tc_db.set_request_workspace("rista-ws")
    try:
        ok = dash_app.get_scenario_script("TC-OK-01")
        assert ok["file"] == "tests/rista-ws/test_login.py"
        assert ok["lines"] == 2
        assert "def test_login():" in ok["content"]

        with pytest.raises(HTTPException) as exc_cross:
            dash_app.get_scenario_script("TC-BAD-CROSS")
        assert exc_cross.value.status_code == 403

        with pytest.raises(HTTPException) as exc_trav:
            dash_app.get_scenario_script("TC-BAD-TRAV")
        assert exc_trav.value.status_code == 403

        with pytest.raises(HTTPException) as exc_miss:
            dash_app.get_scenario_script("TC-MISS-01")
        assert exc_miss.value.status_code == 404
    finally:
        tc_db.reset_request_workspace(tok)


def test_tool_approval_policy_and_live_pause_resume(tmp_path):
    import json
    import threading
    import time
    from dashboard import openrouter_runner as orr

    assert orr.needs_tool_approval("run_command", {"command": "echo hello"}, "auto") is True
    assert orr.needs_tool_approval("run_command", {"command": "pytest tests/ -q"}, "auto") is False
    assert orr.needs_tool_approval("write_file", {"path": "tests/rista-ws/a.py"}, "auto") is False
    assert orr.needs_tool_approval("write_file", {"path": "tests/rista-ws/a.py"}, "ask") is True
    assert orr.needs_tool_approval("run_command", {"command": "echo hello"}, "ask", session_allowed=True) is False

    def _run_case(decision: str):
        events = []
        buf = {"lines": [], "done": False}
        sdir = tmp_path / f"sess_{decision}"
        sdir.mkdir(parents=True, exist_ok=True)
        calls = {"n": 0}

        def fake_llm(messages, model, tools=None, api_key=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return {
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    "choices": [{
                        "message": {
                            "content": "",
                            "tool_calls": [{
                                "id": "call_1",
                                "function": {"name": "run_command", "arguments": json.dumps({"command": "echo hello"})},
                            }],
                        }
                    }],
                }
            last_tool = [m["content"] for m in messages if m.get("role") == "tool"][-1]
            return {
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                "choices": [{"message": {"content": f"DONE:{last_tool}"}}],
            }

        def _approver():
            deadline = time.time() + 5
            while time.time() < deadline:
                pending = buf.get("pending_approval")
                if isinstance(pending, dict) and pending.get("id"):
                    assert orr.resolve_approval(buf, pending["id"], decision) is True
                    return
                time.sleep(0.02)

        t = threading.Thread(target=_approver, daemon=True)
        t.start()
        status, res, *_ = orr.run_openrouter_turn(
            sid=f"s_{decision}",
            sdir=sdir,
            system_ctx="test",
            user_prompt="echo hello",
            model="gemini-4-hydrogen-low",
            resume=False,
            do_handoff=False,
            root_dir=tmp_path,
            session_cwd=tmp_path,
            workspace_id="rista-ws",
            buf=buf,
            emit=events.append,
            llm_call=fake_llm,
            approval_mode="ask",
            approval_timeout=5,
        )
        t.join(timeout=2)
        return status, res, events

    st_rej, res_rej, ev_rej = _run_case("reject")
    assert st_rej == "done"
    assert any(e.get("type") == "approval_request" and e.get("preview") == "echo hello" for e in ev_rej)
    assert any(e.get("type") == "approval_resolved" and e.get("decision") == "reject" for e in ev_rej)
    assert "APPROVAL REJECTED" in res_rej["result"]

    st_ok, res_ok, ev_ok = _run_case("allow")
    assert st_ok == "done"
    assert any(e.get("type") == "approval_resolved" and e.get("decision") == "allow" for e in ev_ok)
    assert "hello" in res_ok["result"]
    assert "APPROVAL REJECTED" not in res_ok["result"]


def test_index_html_rista_ux_markers():
    html = (Path(__file__).resolve().parent.parent / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    assert "↻ Compact" in html
    assert "'/compact'" in html
    assert 'id="slashPop"' in html
    assert 'id="scriptViewBackdrop"' in html
    assert 'id="secretsBackdrop"' in html
    assert 'id="secretsBtn"' in html
    assert 'id="approvalBackdrop"' in html
    assert 'id="aiApprovalBtn"' in html
    assert "approval_request" in html
    assert "/approve" in html


def test_openrouter_action_rules_enforces_qa_only_refusal():
    from dashboard import openrouter_runner as orr

    rules = orr._OPENROUTER_ACTION_RULES
    assert "STRICT QA-ONLY SCOPE" in rules
    assert "REFUSE politely" in rules
    assert "WITHOUT calling any file or shell tools" in rules
    assert "target URL" in rules


def test_prompt_language_matching_and_qa_flow_rules():
    import qa_harness
    from dashboard import openrouter_runner as orr

    ctx = qa_harness.QA_HARNESS_CONTEXT
    assert len(ctx) < 1100
    assert "ALWAYS match the user's language" in ctx
    assert "Bahasa Indonesia" in ctx

    rules = orr._OPENROUTER_ACTION_RULES
    assert "LANGUAGE MATCHING (MANDATORY)" in rules
    assert "Bahasa Indonesia" in rules
    assert "dummy" in rules.lower() and "demo" in rules.lower()
    assert "DO NOT call `draft_test_cases` yet" in rules
    assert "STOP immediately" in rules and "self-approve" in rules
    assert "[Active Workspace Context]" in rules and "rejected" in rules


def test_dani_poc_fixes_proposal_buttons_and_action_rules():
    from dashboard import openrouter_runner as orr

    rules = orr._OPENROUTER_ACTION_RULES
    assert "auto" in rules.lower() and "mkdir" in rules
    assert "'ok'" in rules and "'oke'" in rules
    assert "ACTION-FIRST `fix` / `perbaiki`" in rules
    assert "cookie consent" in rules.lower() and "Workspace Secrets" in rules

    html = (Path(__file__).resolve().parent.parent / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    assert "aiTurnRegisteredDrafts" in html
    assert "berhasil didaftarkan" in html
    assert "mendaftarkan" in html


def test_role_model_labels_and_live_cms_provider_mapping(monkeypatch, tmp_path):
    from dashboard import cms, openrouter_runner as orr

    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "cms_role_models.db")
    monkeypatch.setenv("AI_PROVIDER", "openrouter")

    models = cms.list_models(include_disabled=True, provider="openrouter")
    labels = {m["label"] for m in models}
    assert labels == {"Fast", "Balanced", "Coder", "Reasoning", "Flagship", "Ultra"}
    for m in models:
        for forbidden in ("$", "claude", "gemini", "qwen", "mahyra"):
            assert forbidden not in m["label"].lower(), f"Leak '{forbidden}' in label {m['label']}"
            assert forbidden not in m["description"].lower(), f"Leak '{forbidden}' in desc {m['description']}"

    # Ultra is enterprise-only and carries 15x credit multiplier
    from dashboard import subscription

    assert subscription.MODEL_CREDIT_MULTIPLIER["anthropic/claude-opus-4.6"] == 15.0
    subscription.set_workspace_tier("pro-ws", "pro")
    ok_pro, code_pro, _ = subscription.check_tier_access("pro-ws", "anthropic/claude-opus-4.6", "low")
    assert ok_pro is False and code_pro == 403
    subscription.set_workspace_tier("ent-ws", "enterprise")
    ok_ent, code_ent, _ = subscription.check_tier_access("ent-ws", "anthropic/claude-opus-4.6", "low")
    assert ok_ent is True and code_ent == 200

    # Public /api/subscription must NOT expose provider_model_id
    tok = tc_db.set_request_workspace("rista-ws")
    try:
        sub = dash_app.get_subscription_info()
        assert all("provider_model_id" not in m for m in sub["models"])
    finally:
        tc_db.reset_request_workspace(tok)

    # Live CMS override takes effect immediately without restart or deploy
    updated = cms.update_model(
        "anthropic/claude-sonnet-4.6",
        provider_model_id="anthropic/claude-sonnet-5.6",
    )
    assert updated["provider_model_id"] == "anthropic/claude-sonnet-5.6"
    assert orr.resolve_openrouter_model("anthropic/claude-sonnet-4.6") == "anthropic/claude-sonnet-5.6"
    assert orr.resolve_openrouter_model("flagship") == "anthropic/claude-sonnet-5.6"

    # Legacy vendor-branded label auto-migrates on ensure_cms_seeded()
    con = tc_db.get_connection()
    con.execute("UPDATE cms_models SET label = 'Qwen3 Coder Next' WHERE id = 'qwen/qwen3-coder-next'")
    con.commit()
    con.close()
    cms.ensure_cms_seeded()
    by_id = {m["id"]: m for m in cms.list_models(include_disabled=True, provider="openrouter")}
    assert by_id["qwen/qwen3-coder-next"]["label"] == "Coder"


def test_safe_gzip_middleware_compresses_html_skips_sse_and_respects_env(monkeypatch):
    import asyncio
    import gzip

    async def _call(path: str, payload: bytes, content_type: str) -> tuple[dict[str, str], bytes]:
        async def _inner(scope, receive, send):
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", content_type.encode("latin-1")),
                    (b"content-length", str(len(payload)).encode("latin-1")),
                ],
            })
            await send({"type": "http.response.body", "body": payload})

        mw = dash_app._SafeGZipMiddleware(_inner, minimum_size=1024, compresslevel=5)
        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [(b"accept-encoding", b"gzip")],
        }
        messages = []

        async def _receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(msg):
            messages.append(msg)

        await mw(scope, _receive, _send)
        start = next(m for m in messages if m["type"] == "http.response.start")
        hdrs = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start["headers"]}
        body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
        return hdrs, body

    html = (b"<html><body>" + b"mahyrAI dashboard content " * 200 + b"</body></html>")
    monkeypatch.setenv("MAHYRAI_GZIP", "1")

    hdrs, body = asyncio.run(_call("/static/index.html", html, "text/html; charset=utf-8"))
    assert hdrs.get("content-encoding") == "gzip"
    assert gzip.decompress(body) == html
    assert len(body) < len(html) / 5

    hdrs_sse, body_sse = asyncio.run(_call("/api/ai/sessions/abc/stream", html, "text/event-stream"))
    assert "gzip" not in (hdrs_sse.get("content-encoding") or "").lower()
    assert body_sse == html

    hdrs_png, body_png = asyncio.run(_call("/static/logo-mark.png", html, "image/png"))
    assert "gzip" not in (hdrs_png.get("content-encoding") or "").lower()
    assert body_png == html

    hdrs_media, body_media = asyncio.run(_call("/api/ai/media/demo.bin", html, "application/octet-stream"))
    assert "gzip" not in (hdrs_media.get("content-encoding") or "").lower()
    assert body_media == html

    monkeypatch.setenv("MAHYRAI_GZIP", "0")
    hdrs_off, body_off = asyncio.run(_call("/static/index.html", html, "text/html; charset=utf-8"))
    assert "gzip" not in (hdrs_off.get("content-encoding") or "").lower()
    assert body_off == html
