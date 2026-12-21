"""Test cases Web SauceDemo (Login Negatif, Sortir Produk, Checkout E2E, Logout)."""
from contextlib import contextmanager
from pathlib import Path
from playwright.sync_api import sync_playwright

from tests import tcdata
from tests.web_helpers import (
    dismiss_web_obstacles,
    evidence_dir,
    goto_and_wait,
    launch_web_browser,
    save_playwright_video,
    wait_page_ready,
)

BASE_URL = "https://www.saucedemo.com"


def _log_tc(code: str, expected: str, result: str) -> None:
    print(f"[TC] {code} | Expected: {expected} | Result: {result}", flush=True)


def _snap_val(page, ev: Path, name: str) -> None:
    page.screenshot(path=str(ev / f"VAL_{name}.png"))


def _login(page, username: str, password: str) -> None:
    page.locator("[data-test='username']").fill(username)
    page.locator("[data-test='password']").fill(password)
    page.locator("[data-test='login-button']").click()


@contextmanager
def _saucedemo_session(tc_code: str):
    """Buka browser Playwright untuk SauceDemo dan simpan rekaman video per TC."""
    ev = evidence_dir()
    vid_dir = ev / f"_vid_{tc_code.lower()}"
    vid_dir.mkdir(parents=True, exist_ok=True)
    webm_path = None
    with sync_playwright() as p:
        browser = launch_web_browser(p, headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            record_video_dir=str(vid_dir),
            record_video_size={"width": 1280, "height": 800},
        )
        page = context.new_page()
        try:
            goto_and_wait(page, BASE_URL)
            yield page, ev
            webm_path = Path(page.video.path()) if page.video else None
        finally:
            context.close()
            browser.close()
    if webm_path and webm_path.exists():
        save_playwright_video(webm_path, ev / f"{tc_code}.mp4")


def test_saucedemo_login_negative():
    """SAUCE-WEB-001: Login negatif dengan akun terkunci dan password salah."""
    locked_user = tcdata.get("locked_username", "locked_out_user")
    valid_user = tcdata.get("username", "standard_user")
    valid_pass = tcdata.get("password", "secret_sauce")
    wrong_pass = tcdata.get("wrong_password", "salah_password")

    with _saucedemo_session("SAUCE-WEB-001") as (page, ev):
        _login(page, locked_user, valid_pass)
        err_locked = page.locator("[data-test='error']").inner_text(timeout=5000)
        assert "locked out" in err_locked.lower(), f"Error locked_out tidak sesuai: {err_locked}"
        _snap_val(page, ev, "SAUCE-WEB-001_locked")

        _login(page, valid_user, wrong_pass)
        err_invalid = page.locator("[data-test='error']").inner_text(timeout=5000)
        assert "do not match" in err_invalid.lower(), f"Error invalid password tidak sesuai: {err_invalid}"
        _snap_val(page, ev, "SAUCE-WEB-001_wrong_pass")
        _log_tc("SAUCE-WEB-001", "Pesan error tampil untuk akun terkunci & password salah", "PASS")


def test_saucedemo_login_and_sort():
    """SAUCE-WEB-002: Login valid dan sortir produk termurah ke termahal."""
    user = tcdata.get("username", "standard_user")
    pwd = tcdata.get("password", "secret_sauce")
    sort_opt = tcdata.get("sort_option", "lohi")

    with _saucedemo_session("SAUCE-WEB-002") as (page, ev):
        _login(page, user, pwd)
        page.wait_for_url("**/inventory.html", timeout=10000)
        wait_page_ready(page)
        assert page.locator(".inventory_item").count() > 0, "Daftar produk kosong"

        page.locator("[data-test='product-sort-container']").select_option(sort_opt)
        prices = [
            float(el.inner_text().replace("$", "").strip())
            for el in page.locator(".inventory_item_price").all()
        ]
        assert prices == sorted(prices), f"Urutan harga tidak sesuai low-to-high: {prices}"
        _snap_val(page, ev, "SAUCE-WEB-002_sorted")
        _log_tc("SAUCE-WEB-002", "Berhasil login & sortir produk termurah ke termahal", f"PASS ({len(prices)} produk)")


def test_saucedemo_checkout():
    """SAUCE-WEB-003: Tambah 2 produk ke keranjang dan selesaikan checkout."""
    user = tcdata.get("username", "standard_user")
    pwd = tcdata.get("password", "secret_sauce")
    first_name = tcdata.get("first_name", "Budi")
    last_name = tcdata.get("last_name", "Santoso")
    postal_code = tcdata.get("postal_code", "12345")

    with _saucedemo_session("SAUCE-WEB-003") as (page, ev):
        _login(page, user, pwd)
        page.wait_for_url("**/inventory.html", timeout=10000)
        wait_page_ready(page)

        add_buttons = page.locator("button[data-test^='add-to-cart-']")
        add_buttons.nth(0).click()
        add_buttons.nth(0).click()
        badge = page.locator(".shopping_cart_badge").inner_text(timeout=5000)
        assert badge == "2", f"Jumlah keranjang diharapkan 2, aktual {badge}"

        page.locator(".shopping_cart_link").click()
        page.wait_for_url("**/cart.html", timeout=10000)
        page.locator(".cart_item").first.wait_for(state="visible", timeout=5000)
        assert page.locator(".cart_item").count() == 2, "Item di keranjang tidak berjumlah 2"
        _snap_val(page, ev, "SAUCE-WEB-003_cart")

        page.locator("[data-test='checkout']").click()
        page.wait_for_url("**/checkout-step-one.html", timeout=10000)
        page.locator("[data-test='firstName']").fill(first_name)
        page.locator("[data-test='lastName']").fill(last_name)
        page.locator("[data-test='postalCode']").fill(postal_code)
        page.locator("[data-test='continue']").click()

        page.wait_for_url("**/checkout-step-two.html", timeout=10000)
        page.locator(".summary_total_label").wait_for(state="visible", timeout=5000)
        _snap_val(page, ev, "SAUCE-WEB-003_overview")

        page.locator("[data-test='finish']").click()
        page.wait_for_url("**/checkout-complete.html", timeout=10000)
        complete_header = page.locator(".complete-header").inner_text(timeout=5000)
        assert "thank you for your order" in complete_header.lower(), f"Konfirmasi tidak sesuai: {complete_header}"
        _snap_val(page, ev, "SAUCE-WEB-003_complete")
        _log_tc("SAUCE-WEB-003", "Checkout 2 produk berhasil hingga konfirmasi pesanan", "PASS")


def test_saucedemo_logout():
    """SAUCE-WEB-004: Logout dari halaman inventory kembali ke halaman login."""
    user = tcdata.get("username", "standard_user")
    pwd = tcdata.get("password", "secret_sauce")

    with _saucedemo_session("SAUCE-WEB-004") as (page, ev):
        _login(page, user, pwd)
        page.wait_for_url("**/inventory.html", timeout=10000)
        wait_page_ready(page)

        page.locator("#react-burger-menu-btn").click()
        page.locator("#logout_sidebar_link").click()
        page.wait_for_url(f"{BASE_URL}/", timeout=10000)
        assert page.locator("[data-test='login-button']").is_visible(), "Tombol login tidak tampil setelah logout"
        _snap_val(page, ev, "SAUCE-WEB-004_logout")
        _log_tc("SAUCE-WEB-004", "Berhasil logout dan kembali ke halaman login", "PASS")
