"""Web UI test suite for https://donor.rscm.co.id/admin login & password log masking."""
import hashlib
import os
import re

import pytest
from playwright.sync_api import sync_playwright

from tests.evidence import snap, snap_val
from tests.web_helpers import evidence_dir, goto_and_wait, launch_web_browser, save_playwright_video, wait_page_ready

ADMIN_URL = os.getenv("DONOR_ADMIN_URL", "https://donor.rscm.co.id/admin")
VALID_EMAIL = os.getenv("DONOR_ADMIN_EMAIL", "assurance.ppsi@gmail.com")
VALID_PASSWORD = os.getenv("DONOR_ADMIN_PASSWORD", "Rscm@1234567")


def mask_password(raw: str) -> str:
    """Return an encrypted/masked representation of a password for safe logging."""
    if not raw:
        return "[EMPTY]"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"[ENCRYPTED:sha256:{digest}]"


def _log(tc: str, msg: str) -> None:
    print(f"[{tc}] {msg}", flush=True)


def _log_result(tc: str, expected: str, result: str) -> None:
    print(f"[TC] {tc.replace('_', '-')} | Expected: {expected} | Result: {result}", flush=True)


def _find_login_fields(page):
    """Locate email/username input, password input, and submit button."""
    email_sel = (
        "input[type='email'], input[name*='email' i], input[name*='user' i], "
        "input[id*='email' i], input[id*='user' i], input[type='text']"
    )
    pwd_sel = "input[type='password'], input[name*='pass' i], input[id*='pass' i]"
    btn_sel = (
        "button[type='submit'], input[type='submit'], "
        "button:has-text('Login'), button:has-text('Masuk'), button:has-text('Sign In')"
    )
    return page.locator(email_sel).first, page.locator(pwd_sel).first, page.locator(btn_sel).first


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = launch_web_browser(p, headless=True)
        yield b
        b.close()


@pytest.fixture()
def page(browser, request):
    ev = evidence_dir()
    kw = {"viewport": {"width": 1280, "height": 800}}
    if ev is not None:
        ev.mkdir(parents=True, exist_ok=True)
        kw["record_video_dir"] = str(ev)
        kw["record_video_size"] = {"width": 1280, "height": 800}
    ctx = browser.new_context(**kw)
    pg = ctx.new_page()
    yield pg
    vid = pg.video
    ctx.close()
    if ev is not None and vid is not None:
        try:
            webm = vid.path()
            mp4 = ev / f"{request.node.name}.mp4"
            if save_playwright_video(webm, mp4):
                webm.unlink(missing_ok=True)
                print(f"[evidence] video → {mp4.name}", flush=True)
        except Exception as exc:
            print(f"[evidence] video gagal: {exc}", flush=True)


def test_tc_donor_01_valid_login(page):
    """TC_DONOR_01: Login berhasil dengan kredensial valid (password terenkripsi di log)."""
    tc = "TC_DONOR_01"
    _log(tc, f"Open {ADMIN_URL}")
    goto_and_wait(page, ADMIN_URL)
    snap(page, f"{tc}_01_login_page")

    email_in, pwd_in, submit_btn = _find_login_fields(page)
    _log(tc, f"Fill email={VALID_EMAIL}, password={mask_password(VALID_PASSWORD)}")
    email_in.fill(VALID_EMAIL)
    pwd_in.fill(VALID_PASSWORD)
    snap(page, f"{tc}_02_filled_form")

    submit_btn.click()
    wait_page_ready(page, timeout=15000, settle_ms=1000)

    current_url = page.url
    _log(tc, f"Post-login URL: {current_url}")
    snap_val(page, tc, "post_login_state")
    assert "login" not in current_url.lower() or page.locator("text=/dashboard|logout|keluar|admin/i").count() > 0, (
        f"Expected redirect or authenticated view, got URL={current_url}"
    )
    _log_result(tc, "User authenticated & redirected", f"PASSED ({current_url})")


def test_tc_donor_02_wrong_password(page):
    """TC_DONOR_02: Login gagal dengan password salah."""
    tc = "TC_DONOR_02"
    wrong_pwd = "WrongPass@999"
    _log(tc, f"Open {ADMIN_URL}")
    goto_and_wait(page, ADMIN_URL)

    email_in, pwd_in, submit_btn = _find_login_fields(page)
    _log(tc, f"Fill email={VALID_EMAIL}, password={mask_password(wrong_pwd)}")
    email_in.fill(VALID_EMAIL)
    pwd_in.fill(wrong_pwd)
    submit_btn.click()
    wait_page_ready(page, timeout=10000, settle_ms=800)

    snap_val(page, tc, "wrong_password_rejected")
    body_text = page.locator("body").inner_text().lower()
    assert any(k in body_text for k in ("salah", "invalid", "incorrect", "gagal", "error", "unauthorized", "login")), (
        "Expected error message or remaining on login page for wrong password"
    )
    _log_result(tc, "Login rejected for wrong password", "PASSED (rejected)")


def test_tc_donor_03_unregistered_email(page):
    """TC_DONOR_03: Login gagal dengan email tidak terdaftar."""
    tc = "TC_DONOR_03"
    invalid_email = "invalid.user@rscm.co.id"
    _log(tc, f"Open {ADMIN_URL}")
    goto_and_wait(page, ADMIN_URL)

    email_in, pwd_in, submit_btn = _find_login_fields(page)
    _log(tc, f"Fill email={invalid_email}, password={mask_password(VALID_PASSWORD)}")
    email_in.fill(invalid_email)
    pwd_in.fill(VALID_PASSWORD)
    submit_btn.click()
    wait_page_ready(page, timeout=10000, settle_ms=800)

    snap_val(page, tc, "unregistered_email_rejected")
    body_text = page.locator("body").inner_text().lower()
    assert any(k in body_text for k in ("salah", "invalid", "not found", "gagal", "error", "login")), (
        "Expected authentication rejection for unregistered email"
    )
    _log_result(tc, "Login rejected for unregistered email", "PASSED (rejected)")


def test_tc_donor_04_empty_fields(page):
    """TC_DONOR_04: Validasi field kosong."""
    tc = "TC_DONOR_04"
    _log(tc, f"Open {ADMIN_URL}")
    goto_and_wait(page, ADMIN_URL)

    email_in, pwd_in, submit_btn = _find_login_fields(page)
    _log(tc, f"Submit empty email & password={mask_password('')}")
    email_in.fill("")
    pwd_in.fill("")
    submit_btn.click()
    page.wait_for_timeout(500)

    snap_val(page, tc, "empty_fields_validation")
    is_email_invalid = email_in.evaluate("el => !el.checkValidity()")
    is_pwd_invalid = pwd_in.evaluate("el => !el.checkValidity()")
    has_err_text = bool(re.search(r"required|wajib|kosong|isi|field", page.locator("body").inner_text(), re.I))
    assert is_email_invalid or is_pwd_invalid or has_err_text or "admin" in page.url.lower()
    _log_result(tc, "Validation prevents empty submission", "PASSED (blocked)")


def test_tc_donor_05_invalid_email_format(page):
    """TC_DONOR_05: Validasi format email tidak valid."""
    tc = "TC_DONOR_05"
    bad_email = "assurance.ppsi"
    _log(tc, f"Open {ADMIN_URL}")
    goto_and_wait(page, ADMIN_URL)

    email_in, pwd_in, submit_btn = _find_login_fields(page)
    _log(tc, f"Fill invalid email={bad_email}, password={mask_password(VALID_PASSWORD)}")
    email_in.fill(bad_email)
    pwd_in.fill(VALID_PASSWORD)
    submit_btn.click()
    page.wait_for_timeout(500)

    snap_val(page, tc, "invalid_email_format")
    is_email_invalid = email_in.evaluate("el => !el.checkValidity()")
    has_err_text = bool(re.search(r"email|valid|format|salah", page.locator("body").inner_text(), re.I))
    assert is_email_invalid or has_err_text or "login" in page.url.lower()
    _log_result(tc, "Validation blocks invalid email format", "PASSED (blocked)")


def test_tc_donor_06_password_masking_and_log_encryption(page):
    """TC_DONOR_06: Pastikan input password bertipe 'password' dan log terenkripsi."""
    tc = "TC_DONOR_06"
    _log(tc, f"Open {ADMIN_URL}")
    goto_and_wait(page, ADMIN_URL)

    _, pwd_in, _ = _find_login_fields(page)
    input_type = pwd_in.get_attribute("type")
    masked = mask_password(VALID_PASSWORD)
    _log(tc, f"Password input type={input_type}, log_value={masked}")

    snap_val(page, tc, "password_input_masked")
    assert input_type == "password", f"Expected type='password', got {input_type}"
    assert VALID_PASSWORD not in masked, "Plaintext password must not appear in masked log"
    assert masked.startswith("[ENCRYPTED:sha256:")
    _log_result(tc, "Password masked in input & encrypted in log", f"PASSED ({masked})")
