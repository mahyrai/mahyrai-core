"""Unit tests for qa_harness.page_inspector, SSRF guards, and upgraded cookie dismissal."""
from __future__ import annotations

import json

from dashboard import openrouter_runner as orr
from qa_harness import page_inspector
from tests import web_helpers


def test_validate_public_url_blocks_ssrf_targets(monkeypatch):
    for bad in (
        "",
        "file:///etc/passwd",
        "ftp://example.com",
        "http://localhost:8000/admin",
        "http://127.0.0.1:8000/login",
        "http://[::1]:8000/",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.1/",
        "http://10.0.0.1/",
        "http://100.106.171.57:8000/",
        "https://mahyr-server.tail046b84.ts.net/login",
        "http://myhost.local/test",
    ):
        err = page_inspector.validate_public_url(bad)
        assert err is not None, f"Expected SSRF block for {bad}"

    # Hostname resolving to private/Tailscale IP is also blocked
    monkeypatch.setattr(
        page_inspector.socket,
        "getaddrinfo",
        lambda host, *a, **kw: [(2, 1, 6, "", ("100.106.171.57", 0))],
    )
    assert page_inspector.validate_public_url("https://rebind.example.com") is not None

    # Public IP passes cleanly
    monkeypatch.setattr(
        page_inspector.socket,
        "getaddrinfo",
        lambda host, *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )
    assert page_inspector.validate_public_url("https://example.com") is None


def test_dismiss_web_obstacles_handles_civic_and_onetrust_cookie_modals():
    assert "#ccc-recommended-settings" in web_helpers._OBSTACLE_SELECTORS
    assert "#ccc-close" in web_helpers._OBSTACLE_SELECTORS
    assert "#onetrust-accept-btn-handler" in web_helpers._OBSTACLE_SELECTORS
    assert "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll" in web_helpers._OBSTACLE_SELECTORS

    clicked = []
    visible = {"#ccc-recommended-settings": True}

    class _FakeLoc:
        def __init__(self, sel: str):
            self.sel = sel

        @property
        def first(self):
            return self

        def is_visible(self, timeout=200):
            return bool(visible.get(self.sel, False))

        def click(self, timeout=1500):
            clicked.append(self.sel)
            visible[self.sel] = False

    class _FakePage:
        def __init__(self):
            self.gotos = []

        def locator(self, sel: str):
            return _FakeLoc(sel)

        def wait_for_timeout(self, ms: int):
            pass

        def wait_for_load_state(self, state: str, timeout: int = 5000):
            pass

        def goto(self, url: str, wait_until: str = "load", timeout: int = 30000):
            self.gotos.append((url, wait_until))
            return None

    pg = _FakePage()
    web_helpers.goto_and_wait(pg, "https://example.com", settle_ms=0)
    assert pg.gotos == [("https://example.com", "domcontentloaded")]
    assert clicked == ["#ccc-recommended-settings"]


def test_openrouter_inspect_page_tool_and_action_rules(tmp_path, monkeypatch):
    tool_names = [t["function"]["name"] for t in orr.TOOLS_SCHEMA]
    assert "inspect_page" in tool_names
    assert "inspect_page(url)" in orr._OPENROUTER_ACTION_RULES
    assert "goto_and_wait" in orr._OPENROUTER_ACTION_RULES

    # SSRF URL is rejected immediately before subprocess execution
    called = {"n": 0}

    def _boom(*a, **kw):
        called["n"] += 1
        raise AssertionError("subprocess should not run for SSRF URL")

    monkeypatch.setattr(orr.subprocess, "run", _boom)
    out, is_err = orr.execute_tool(
        "inspect_page",
        {"url": "http://127.0.0.1:8000/admin"},
        workspace_id="dani-ws",
        root_dir=tmp_path,
        session_cwd=tmp_path,
    )
    assert is_err is True
    assert "Blocked" in out
    assert called["n"] == 0

    # Valid public URL invokes qa_harness.page_inspector and returns sanitized output
    monkeypatch.setattr(
        page_inspector.socket,
        "getaddrinfo",
        lambda host, *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )

    class _FakeProc:
        returncode = 0
        stdout = json.dumps({"ok": True, "final_url": "https://www.nccgroup.com/", "dismissed_obstacles": 1})
        stderr = ""

    monkeypatch.setattr(orr.subprocess, "run", lambda *a, **kw: _FakeProc())
    out_ok, err_ok = orr.execute_tool(
        "inspect_page",
        {"url": "https://microcorruption.com/"},
        workspace_id="dani-ws",
        root_dir=tmp_path,
        session_cwd=tmp_path,
    )
    assert err_ok is False
    parsed = json.loads(out_ok)
    assert parsed["final_url"] == "https://www.nccgroup.com/"
    assert parsed["dismissed_obstacles"] == 1
