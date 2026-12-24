"""Unit test ringan untuk dashboard/ai_harness.py (tanpa LLM live / device)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dashboard import ai_harness  # noqa: E402


def test_adapter_init_text_and_result():
    adapter = ai_harness.AgyStreamAdapter(ROOT, "claude-sonnet-5-5-low")

    evs, turn_done, res = adapter.feed({
        "event": "init",
        "conversation_id": "conv-123",
        "init": {"cwd": "/tmp/proj"},
    })
    assert not turn_done and res is None
    assert evs == [{
        "type": "system",
        "subtype": "init",
        "model": "claude-sonnet-5-5-low",
        "cwd": "/tmp/proj",
        "session_id": "conv-123",
    }]

    # user_input diabaikan
    evs, turn_done, res = adapter.feed({
        "event": "step_update",
        "step_update": {"step_index": 0, "step_type": "user_input", "state": "DONE"},
    })
    assert evs == [] and not turn_done and res is None

    # agent_response ACTIVE lalu DONE
    evs, turn_done, _ = adapter.feed({
        "event": "step_update",
        "step_update": {
            "step_index": 1,
            "step_type": "agent_response",
            "state": "ACTIVE",
            "text_delta": "Halo ",
        },
    })
    assert not turn_done
    assert evs[0]["event"]["type"] == "content_block_start"
    assert evs[1]["event"]["delta"] == {"type": "text_delta", "text": "Halo "}

    evs, turn_done, _ = adapter.feed({
        "event": "step_update",
        "step_update": {
            "step_index": 1,
            "step_type": "agent_response",
            "state": "DONE",
            "text_delta": "dunia",
        },
    })
    assert turn_done is True
    assert evs[0]["event"]["delta"] == {"type": "text_delta", "text": "dunia"}
    assert evs[1]["event"]["type"] == "content_block_stop"

    evs, turn_done, res = adapter.feed({
        "event": "result",
        "result": {
            "conversation_id": "conv-123",
            "status": "SUCCESS",
            "duration_seconds": 1.25,
            "num_turns": 1,
            "usage": {"total_tokens": 5300, "cache_read_tokens": 1200},
        },
    })
    assert not turn_done
    assert res["subtype"] == "success"
    assert res["duration_ms"] == 1250
    assert res["usage"]["total_tokens"] == 5300
    assert evs == [res]


def test_adapter_thinking_and_tool_steps():
    adapter = ai_harness.AgyStreamAdapter(ROOT, None)
    assert adapter.model == "agy-default"

    evs, _, _ = adapter.feed({
        "event": "step_update",
        "step_update": {
            "step_index": 1,
            "step_type": "thought",
            "state": "ACTIVE",
            "text_delta": "cek file...",
        },
    })
    assert evs[0]["event"]["content_block"] == {"type": "thinking"}
    assert evs[1]["event"]["delta"] == {"type": "thinking_delta", "thinking": "cek file..."}

    # step baru (tool) otomatis menutup block thinking sebelumnya
    evs, _, _ = adapter.feed({
        "event": "step_update",
        "step_update": {
            "step_index": 2,
            "step_type": "tool",
            "tool_name": "run_command",
            "state": "DONE",
            "tool_info": {
                "name": "run_command",
                "parameters": {"CommandLine": "ls /tmp"},
                "output": "ok",
            },
        },
    })
    types = [e["event"]["type"] for e in evs if e["type"] == "stream_event"]
    assert types == ["content_block_stop", "content_block_start", "content_block_delta", "content_block_stop"]
    assert evs[-1] == {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}


def test_recover_orphaned_sessions_and_any_running(tmp_path):
    s_run = tmp_path / "20261214-000001-aaa"
    s_done = tmp_path / "20261214-000002-bbb"
    s_bad = tmp_path / "20261214-000003-ccc"
    for d in (s_run, s_done, s_bad):
        d.mkdir()

    (s_run / "meta.json").write_text(json.dumps({"id": s_run.name, "status": "running"}))
    (s_done / "meta.json").write_text(json.dumps({"id": s_done.name, "status": "done"}))
    (s_bad / "meta.json").write_text("{broken json")

    assert ai_harness.any_running(tmp_path) is True
    assert ai_harness.any_running(tmp_path, except_sid=s_run.name) is False

    ai_harness.recover_orphaned_sessions(tmp_path)

    m_run = json.loads((s_run / "meta.json").read_text())
    m_done = json.loads((s_done / "meta.json").read_text())
    assert m_run["status"] == "error"
    assert m_run["error_detail"] == "server restart"
    assert m_done["status"] == "done"
    assert ai_harness.any_running(tmp_path) is False


def test_session_conversation_id_and_with_media(tmp_path):
    sdir = tmp_path / "sess"
    sdir.mkdir()
    assert ai_harness.session_conversation_id(sdir, {}) is None
    assert ai_harness.session_conversation_id(sdir, {"claude_session_id": "cid-meta"}) == "cid-meta"

    (sdir / "events.jsonl").write_text(
        "\n".join([
            "{bad",
            json.dumps({"type": "system", "subtype": "init", "session_id": "cid-1"}),
            json.dumps({"type": "system", "subtype": "init", "session_id": "cid-2"}),
        ])
    )
    assert ai_harness.session_conversation_id(sdir, {}) == "cid-2"

    media_dir = tmp_path / "media"
    assert ai_harness.with_media("cek ini", [], media_dir) == "cek ini"
    out = ai_harness.with_media("", ["a.png"], media_dir)
    assert "(user melampirkan file tanpa teks)" in out
    assert str(media_dir / "a.png") in out


def test_build_run_context(tmp_path):
    runs = tmp_path / "runs"
    r1 = runs / "20261214-100000-aaa"
    r2 = runs / "20261214-110000-bbb"
    (r1 / "evidence").mkdir(parents=True)
    (r2 / "evidence").mkdir(parents=True)

    (r1 / "meta.json").write_text(json.dumps({
        "status": "failed", "caps": "vivo_y29", "duration": 12.4,
        "tests": ["tests/test_login.py"],
    }))
    (r1 / "result.xml").write_text(
        '<testsuite><testcase classname="tests.test_login" name="test_login">'
        '<failure message="NoSuchElementException">btnLogin not found</failure>'
        '</testcase></testsuite>'
    )
    (r1 / "evidence" / "test_login.xml").write_text("<hierarchy/>")
    (r1 / "evidence" / "test_login.png").write_bytes(b"png")

    (r2 / "meta.json").write_text(json.dumps({"status": "passed", "caps": "vivo_y29"}))

    ctx = ai_harness.build_run_context(runs, "latest_failed")
    assert "20261214-100000-aaa" in ctx
    assert "NoSuchElementException" in ctx
    assert "test_login.xml" in ctx
    assert "UI hierarchy XML fail:" in ctx

    ctx_latest = ai_harness.build_run_context(runs, "latest")
    assert "20261214-110000-bbb" in ctx_latest


def test_slim_harness_context_and_session_handoff(tmp_path):
    # Harness context harus tetap ringkas (< 1100 chars) & bebas instruksi developer repo
    assert len(ai_harness.AI_HARNESS_CONTEXT) < 1100
    assert "AGENTS.md" not in ai_harness.AI_HARNESS_CONTEXT
    assert "docs/tracker/" not in ai_harness.AI_HARNESS_CONTEXT
    assert "qa_harness.tc_cli draft" in ai_harness.AI_HARNESS_CONTEXT
    assert "qa_harness.tc_cli approve" in ai_harness.AI_HARNESS_CONTEXT

    sdir = tmp_path / "20261221-224500-abc123"
    sdir.mkdir()
    (sdir / "meta.json").write_text(json.dumps({
        "id": sdir.name,
        "title": "Fix login timeout",
        "messages": 2,
        "total_tokens": 14500,
    }))
    (sdir / "events.jsonl").write_text("\n".join([
        json.dumps({"type": "prompt", "prompt": "cek kenapa login timeout"}),
        json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Timeout terjadi di selector #login-btn."}}}),
        json.dumps({"type": "result", "subtype": "success"}),
    ]))
    handoff = ai_harness.build_session_handoff(sdir)
    assert "Fix login timeout" in handoff
    assert "14500" in handoff
    assert "cek kenapa login timeout" in handoff
    assert "Timeout terjadi di selector #login-btn." in handoff


def test_collect_turn_runs(tmp_path):
    runs = tmp_path / "runs"
    old_r = runs / "20261221-100000-old"
    new_r = runs / "20261221-230005-new"
    other_ws = runs / "20261221-230006-oth"
    for d in (old_r, new_r, other_ws):
        d.mkdir(parents=True)

    (old_r / "meta.json").write_text(json.dumps({"id": old_r.name, "workspace_id": "default", "started": 1000.0, "status": "passed"}))
    (new_r / "meta.json").write_text(json.dumps({
        "id": new_r.name, "workspace_id": "default", "started": 2005.0,
        "status": "passed", "passed": 6, "total": 6, "duration": 2.1, "tests": ["tests/test_dummy_db.py"],
    }))
    (other_ws / "meta.json").write_text(json.dumps({"id": other_ws.name, "workspace_id": "acme", "started": 2006.0, "status": "failed"}))

    found = ai_harness._collect_turn_runs(runs, started=2000.0, workspace_id="default")
    assert len(found) == 1
    assert found[0]["id"] == new_r.name
    assert found[0]["passed"] == 6 and found[0]["total"] == 6
