"""Playwright E2E self-tests for mahyrAI dashboard (0 AI tokens, auto-cleaned)."""
from playwright.sync_api import expect

from self_tests.conftest import BASE_URL, ROOT, WORKSPACE, open_journey


def test_01_login_and_dashboard_layout(authed_page):
    ws_badge = authed_page.locator("#wsBadge")
    expect(ws_badge).to_be_visible()
    expect(ws_badge).to_contain_text(WORKSPACE)
    expect(authed_page.locator("#modRail")).to_be_visible()
    expect(authed_page.locator("#modRailList")).to_be_visible()
    if authed_page.locator("#modRailList .mod-grp").count() == 0:
        resp = authed_page.request.post(
            f"{BASE_URL}/api/scenarios",
            data={
                "code": "SELF-E2E-LAYOUT-01",
                "title": "Self E2E Layout Seed",
                "module": "Web SelfE2E",
                "pytest_path": f"tests/{WORKSPACE}/test_self_e2e_layout.py::test_self_e2e_layout_01",
                "status": "draft",
            },
        )
        assert resp.status == 201, resp.text()
        authed_page.reload(wait_until="networkidle")
    expect(authed_page.locator("#modRailList .mod-grp").first).to_be_visible(timeout=15000)


def test_02_add_tc_command_multifile_and_no_autodispatch(authed_page, tmp_path):
    open_journey(authed_page, "Web SauceDemo", f"tests/{WORKSPACE}/test_saucedemo_inventory.py")

    ai_calls = []

    def _on_req(req):
        if req.method == "POST" and "/api/ai/sessions" in req.url:
            ai_calls.append(req.url)

    authed_page.on("request", _on_req)

    authed_page.locator("section.split-mod-pane .add-tc-btn").click()
    modal = authed_page.locator("#addTcModal")
    expect(modal).to_be_visible()

    authed_page.fill("#addTcCode", "SELF-E2E-01")
    authed_page.fill("#addTcTitle", "Self E2E Add TC Media")
    authed_page.select_option("#addTcPriority", "high")
    authed_page.fill("#addTcTags", "smoke, regression")
    authed_page.fill("#addTcCommand", "Cek command text only tersimpan")

    shot = tmp_path / "self_e2e_shot.png"
    prd = tmp_path / "self_e2e_prd.pdf"
    vid = tmp_path / "self_e2e_vid.mp4"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"shot")
    prd.write_bytes(b"%PDF-1.4\n%self-e2e\n")
    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"vid")

    authed_page.locator("#addTcFiles").set_input_files([str(shot), str(prd), str(vid)])
    expect(authed_page.locator("#addTcMediaList .addtc-chip")).to_have_count(3, timeout=15000)

    authed_page.locator("#addTcSave").click()
    expect(modal).to_be_hidden(timeout=15000)

    row = authed_page.locator('section.split-mod-pane tr[data-code="SELF-E2E-01"]')
    expect(row).to_be_visible(timeout=15000)
    expect(row).to_contain_text("NO SCRIPT")
    expect(row.locator(".row-gen")).to_be_visible()
    assert row.locator(".rowrun.chrome").count() == 0
    assert ai_calls == []

    resp = authed_page.request.get(f"{BASE_URL}/api/scenarios")
    assert resp.ok
    scenarios = resp.json()["scenarios"]
    created = next(s for s in scenarios if s["code"] == "SELF-E2E-01")
    assert created["description"] == "Cek command text only tersimpan"
    assert len(created["attachments"]) == 3
    assert created["pytest_path"].endswith("::test_self_e2e_01")
    assert created["script_exists"] is False


def test_03_draft_gate_approve_and_reject(authed_page):
    script_file = ROOT / "tests" / WORKSPACE / "test_self_e2e_draft.py"
    script_file.parent.mkdir(parents=True, exist_ok=True)
    script_file.write_text("def test_self_e2e_app():\n    pass\n", encoding="utf-8")

    for code, title, fn in (
        ("SELF-E2E-APP", "Self E2E Draft Approve", "test_self_e2e_app"),
        ("SELF-E2E-REJ", "Self E2E Draft Reject", "test_self_e2e_rej"),
    ):
        resp = authed_page.request.post(
            f"{BASE_URL}/api/scenarios",
            data={
                "code": code,
                "title": title,
                "module": "Web SelfE2E",
                "pytest_path": f"tests/{WORKSPACE}/test_self_e2e_draft.py::{fn}",
                "status": "draft",
            },
        )
        assert resp.ok, resp.text()

    open_journey(authed_page, "Web SelfE2E", f"tests/{WORKSPACE}/test_self_e2e_draft.py")

    grp = authed_page.locator('#modRailList .mod-grp[data-mod="Web SelfE2E"]')
    expect(grp).to_contain_text("2 draft", ignore_case=True)

    row_app = authed_page.locator('section.split-mod-pane tr[data-code="SELF-E2E-APP"]')
    row_rej = authed_page.locator('section.split-mod-pane tr[data-code="SELF-E2E-REJ"]')
    expect(row_app).to_contain_text("DRAFT")
    expect(row_rej).to_contain_text("DRAFT")

    row_rej.locator(".row-reject").click()
    expect(row_rej).to_be_hidden(timeout=15000)

    row_app.locator(".row-approve").click()
    expect(row_app.locator(".rowrun.chrome")).to_be_visible(timeout=15000)
    expect(row_app.locator(".rowrun.firefox")).to_be_visible(timeout=15000)
    assert row_app.locator(".row-approve").count() == 0


def test_04_generate_to_browser_buttons_transition(authed_page):
    script_file = ROOT / "tests" / WORKSPACE / "test_self_e2e_gen.py"
    script_file.unlink(missing_ok=True)

    resp = authed_page.request.post(
        f"{BASE_URL}/api/scenarios",
        data={
            "code": "SELF-E2E-GEN",
            "title": "Self E2E Generate Transition",
            "module": "Web SelfE2E",
            "pytest_path": f"tests/{WORKSPACE}/test_self_e2e_gen.py::test_self_e2e_gen",
            "status": "active",
        },
    )
    assert resp.ok, resp.text()

    open_journey(authed_page, "Web SelfE2E", f"tests/{WORKSPACE}/test_self_e2e_gen.py")
    row = authed_page.locator('section.split-mod-pane tr[data-code="SELF-E2E-GEN"]')
    expect(row).to_contain_text("NO SCRIPT")
    expect(row.locator(".row-gen")).to_be_visible()
    assert row.locator(".rowrun.chrome").count() == 0

    script_file.parent.mkdir(parents=True, exist_ok=True)
    script_file.write_text("def test_self_e2e_gen():\n    pass\n", encoding="utf-8")

    authed_page.reload(wait_until="networkidle")
    row = authed_page.locator('section.split-mod-pane tr[data-code="SELF-E2E-GEN"]')
    expect(row).to_be_visible(timeout=15000)
    assert row.locator(".row-gen").count() == 0
    expect(row.locator(".rowrun.chrome")).to_be_visible(timeout=15000)
    expect(row.locator(".rowrun.firefox")).to_be_visible(timeout=15000)


def test_05_upload_negative_guard_rejects_disallowed_ext(authed_page, tmp_path):
    open_journey(authed_page, "Web SauceDemo", f"tests/{WORKSPACE}/test_saucedemo_inventory.py")

    authed_page.locator("section.split-mod-pane .add-tc-btn").click()
    modal = authed_page.locator("#addTcModal")
    expect(modal).to_be_visible()

    authed_page.fill("#addTcCode", "SELF-E2E-BAD")
    authed_page.fill("#addTcTitle", "Self E2E Disallowed Upload")

    evil = tmp_path / "self_e2e_evil.sh"
    evil.write_bytes(b"#!/bin/sh\necho hi\n")
    authed_page.locator("#addTcFiles").set_input_files(str(evil))

    dialogs = []
    authed_page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

    with authed_page.expect_response(lambda r: "/api/ai/media" in r.url, timeout=15000) as resp_info:
        authed_page.locator("#addTcSave").click()

    assert resp_info.value.status == 400
    expect(authed_page.locator("#addTcSave")).to_be_enabled(timeout=10000)
    assert any("tidak didukung" in msg.lower() for msg in dialogs), dialogs
    expect(modal).to_be_visible()
    resp = authed_page.request.get(f"{BASE_URL}/api/scenarios")
    assert all(s["code"] != "SELF-E2E-BAD" for s in resp.json()["scenarios"])
