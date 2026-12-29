"""Unit tests for Core QA Harness Fase 1 (qa_harness package & prompt isolation)."""
import json

import db
import qa_harness
from dashboard import ai_harness


def test_qa_harness_context_clean_and_exported():
    ctx = qa_harness.QA_HARNESS_CONTEXT
    assert ai_harness.AI_HARNESS_CONTEXT == ctx
    assert len(ctx) < 1100
    lower = ctx.lower()
    for forbidden in ("agents.md", "docs/tracker", "master", "branch"):
        assert forbidden not in lower, f"Developer leakage found: {forbidden}"
    for required in ("qa_harness.tc_cli draft", "qa_harness.tc_cli approve", "tests/<workspace_id>/", "open_web_page"):
        assert required in ctx


def test_build_workspace_context_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()

    db.register_test_case(
        code="WSA-WEB-001",
        title="Login Ok",
        module="Web Alpha",
        pytest_path="tests/ws-a/test_alpha_login.py::test_login_ok",
        status="active",
        workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSA-WEB-002",
        title="Login Bad",
        module="Web Alpha",
        pytest_path="tests/ws-a/test_alpha_login.py::test_login_bad",
        status="draft",
        workspace_id="ws-a",
    )
    db.register_test_case(
        code="WSB-API-001",
        title="Secret Endpoint",
        module="API Beta",
        pytest_path="tests/ws-b/test_beta_api.py::test_secret",
        status="active",
        workspace_id="ws-b",
    )

    ctx_a = qa_harness.build_workspace_context("ws-a")
    assert "workspace_id: ws-a" in ctx_a
    assert "script_dir: tests/ws-a/" in ctx_a
    assert "Web Alpha -> tests/ws-a/test_alpha_login.py::test_login_ok (1 active, 0 draft)" in ctx_a
    assert "Web Alpha -> tests/ws-a/test_alpha_login.py::test_login_bad (0 active, 1 draft)" in ctx_a
    assert "API Beta" not in ctx_a
    assert "ws-b" not in ctx_a

    ctx_empty = qa_harness.build_workspace_context("ws-empty")
    assert "workspace_id: ws-empty" in ctx_empty
    assert "script_dir: tests/ws-empty/" in ctx_empty
    assert "none yet" in ctx_empty

    ctx_def = qa_harness.build_workspace_context("default")
    assert "script_dir: tests/" in ctx_def


def test_build_run_context_no_tracker_leak(tmp_path):
    runs = tmp_path / "runs"
    rdir = runs / "20261224-200000-abc123"
    rdir.mkdir(parents=True)
    (rdir / "meta.json").write_text(json.dumps({"status": "failed", "caps": "web", "duration": 3.5}))
    (rdir / "result.xml").write_text(
        '<testsuite><testcase classname="tests.ws_a.test_login" name="test_fail">'
        '<failure message="AssertionError: bad title">assert 1 == 2</failure>'
        '</testcase></testsuite>'
    )
    ctx = qa_harness.build_run_context(runs, rdir.name)
    assert "AssertionError: bad title" in ctx
    assert "docs/tracker" not in ctx


def test_build_run_context_falls_back_to_output_log(tmp_path):
    runs = tmp_path / "runs"
    rdir = runs / "20261229-170403-0ef854"
    (rdir / "evidence").mkdir(parents=True)
    (rdir / "evidence" / "shot.png").write_bytes(b"png")
    (rdir / "evidence" / "ui.xml").write_text("<root/>")
    (rdir / "meta.json").write_text(json.dumps({"status": "failed", "caps": "web", "duration": 32.1}))
    (rdir / "output.log").write_text(
        "[17:04:10] collecting ... collected 1 item\n"
        "[17:04:49] E playwright._impl._errors.TimeoutError: Locator.click: Timeout 30000ms exceeded.\n"
        "[17:04:49] <div id=\"ccc-module\"> intercepts pointer events\n"
        "[17:04:49] FAILED tests/dani-ws/test_microcorruption_auth.py::test_login_valid\n"
    )
    ctx = qa_harness.build_run_context(runs, rdir.name)
    assert "output.log" in ctx
    assert "TimeoutError" in ctx
    assert "ccc-module" in ctx
    assert "edit_file" in ctx
    # Never leak absolute host evidence paths into AI prompts
    assert str(tmp_path) not in ctx
    assert "runs/20261229-170403-0ef854/evidence" in ctx
    assert "runs/20261229-170403-0ef854/evidence/ui.xml" in ctx


def test_generate_title_respects_custom_runs_dir(tmp_path):
    root_dir = tmp_path / "repo"
    root_dir.mkdir()
    custom_runs = tmp_path / "runs_staging"
    run_id = "20261224-201000-deadbe"
    rdir = custom_runs / run_id
    rdir.mkdir(parents=True)
    (rdir / "output.log").write_text("[20:10:01] E AssertionError: button #submit not visible\n")

    sdir = tmp_path / "sess"
    sdir.mkdir()
    (sdir / "meta.json").write_text(json.dumps({"id": "sess", "run_id": run_id, "title": ""}))

    ai_harness.generate_title(sdir, f"troubleshoot {run_id}", root_dir, runs_dir=custom_runs)
    meta = json.loads((sdir / "meta.json").read_text())
    assert "AssertionError: button #submit not visible" in meta["title"]


def test_open_web_page_records_and_converts_video(tmp_path, monkeypatch):
    from pathlib import Path
    from tests import web_helpers

    monkeypatch.setenv("MAHYRAI_RUN_DIR", str(tmp_path))
    monkeypatch.setenv("MAHYRAI_EVIDENCE_VIDEO", "1")
    recorded = {}

    class FakeVideo:
        def __init__(self, path):
            self._path = path

        def path(self):
            return str(self._path)

    class FakePage:
        def __init__(self, vid_path):
            self.video = FakeVideo(vid_path)

    class FakeContext:
        def __init__(self, kwargs):
            recorded["ctx_kwargs"] = kwargs
            vdir = Path(kwargs["record_video_dir"])
            self.webm = vdir / "fake.webm"
            self.webm.write_bytes(b"webm-data")
            self.page = FakePage(self.webm)
            self.closed = False

        def new_page(self):
            return self.page

        def close(self):
            self.closed = True

    class FakeBrowser:
        def __init__(self):
            self.ctx = None
            self.closed = False

        def new_context(self, **kwargs):
            self.ctx = FakeContext(kwargs)
            return self.ctx

        def close(self):
            self.closed = True

    fake_browser = FakeBrowser()
    monkeypatch.setattr(web_helpers, "launch_web_browser", lambda *a, **kw: fake_browser)

    def fake_convert(webm_path, mp4_out):
        recorded["webm_path"] = webm_path
        recorded["mp4_out"] = mp4_out
        mp4_out.write_bytes(b"mp4-data")
        return True

    monkeypatch.setattr(web_helpers, "save_playwright_video", fake_convert)

    with web_helpers.open_web_page(None, "WEB-DEMO-001") as page:
        assert page is fake_browser.ctx.page

    assert "record_video_dir" in recorded["ctx_kwargs"]
    assert fake_browser.ctx.closed is True
    assert fake_browser.closed is True
    assert recorded["mp4_out"] == tmp_path / "evidence" / "WEB-DEMO-001.mp4"
    assert recorded["mp4_out"].read_bytes() == b"mp4-data"
    assert not recorded["webm_path"].exists()


def test_launch_web_browser_auto_records_video(tmp_path, monkeypatch):
    from pathlib import Path
    from tests import web_helpers

    monkeypatch.setenv("MAHYRAI_RUN_DIR", str(tmp_path))
    monkeypatch.setenv("MAHYRAI_EVIDENCE_VIDEO", "1")
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/eval-ws/test_saucedemo_login.py::test_login_valid (call)")

    captured = {}

    class FakeVideo:
        def __init__(self, path):
            self._path = path

        def path(self):
            return str(self._path)

    class FakePage:
        def __init__(self, vid_path):
            self.video = FakeVideo(vid_path) if vid_path else None

    class FakeContext:
        def __init__(self, kwargs):
            captured["kwargs"] = kwargs
            if "record_video_dir" in kwargs:
                self.webm = Path(kwargs["record_video_dir"]) / "auto.webm"
                self.webm.write_bytes(b"webm")
            else:
                self.webm = None
            self.pages = [FakePage(self.webm)]

        def close(self):
            pass

    class FakeRawBrowser:
        def new_context(self, **kwargs):
            return FakeContext(kwargs)

    class FakeChromium:
        def launch(self, **kwargs):
            return FakeRawBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

    monkeypatch.setattr(
        web_helpers,
        "save_playwright_video",
        lambda webm, mp4: (captured.setdefault("mp4", mp4), mp4.write_bytes(b"mp4"), True)[-1],
    )

    browser = web_helpers.launch_web_browser(FakePlaywright())
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.close()

    assert "record_video_dir" in captured["kwargs"]
    assert captured["mp4"] == tmp_path / "evidence" / "test_login_valid.mp4"
    assert not ctx._ctx.webm.exists()

    # When disabled by tier policy (MAHYRAI_EVIDENCE_VIDEO=0), no recording is injected.
    captured.clear()
    monkeypatch.setenv("MAHYRAI_EVIDENCE_VIDEO", "0")
    browser2 = web_helpers.launch_web_browser(FakePlaywright())
    ctx2 = browser2.new_context(viewport={"width": 1280, "height": 800})
    assert "record_video_dir" not in captured["kwargs"]
    ctx2.close()
