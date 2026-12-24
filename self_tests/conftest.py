"""Fixtures and automatic cleanup for mahyrAI self-E2E Playwright suite (0 AI tokens)."""
import os
import sqlite3
from pathlib import Path
from urllib.parse import quote

import pytest
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = os.getenv("SELF_E2E_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
EMAIL = os.getenv("SELF_E2E_EMAIL", "eval@mahyrai.local")
PASSWORD = os.getenv("SELF_E2E_PASSWORD", "eval1234")
WORKSPACE = os.getenv("SELF_E2E_WORKSPACE", "eval-ws")
DB_PATH = Path(os.getenv("SELF_E2E_DB_PATH", str(ROOT / "data" / "dev" / "testcases.db")))
BROWSER_CHANNEL = os.getenv("SELF_E2E_BROWSER_CHANNEL", "chrome").strip()
MEDIA_DIR = ROOT / "dashboard" / "ai" / "media"


def cleanup_self_e2e() -> None:
    """Remove all SELF-E2E-* DB rows, generated test scripts, and uploaded media."""
    if DB_PATH.is_file():
        con = sqlite3.connect(str(DB_PATH))
        try:
            ids = [
                row[0]
                for row in con.execute(
                    "SELECT id FROM test_cases WHERE workspace_id = ? AND code LIKE 'SELF-E2E-%'",
                    (WORKSPACE,),
                ).fetchall()
            ]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                for table in ("test_steps", "test_vars", "test_data"):
                    con.execute(f"DELETE FROM {table} WHERE tc_id IN ({placeholders})", ids)
                con.execute(f"DELETE FROM test_cases WHERE id IN ({placeholders})", ids)
                con.commit()
        finally:
            con.close()

    ws_tests = ROOT / "tests" / WORKSPACE
    if ws_tests.is_dir():
        for script_file in ws_tests.glob("test_self_e2e_*.py"):
            script_file.unlink(missing_ok=True)

    if MEDIA_DIR.is_dir():
        for media_file in MEDIA_DIR.glob("*_self_e2e_*"):
            media_file.unlink(missing_ok=True)


def open_journey(page, module: str, file_path: str) -> None:
    """Navigate directly to a module/journey split view and wait for the scenario table."""
    url = f"{BASE_URL}/?module={quote(module)}&file={quote(file_path)}"
    page.goto(url, wait_until="networkidle")
    expect(page.locator("section.split-mod-pane table.axis-table")).to_be_visible(timeout=15000)


@pytest.fixture(autouse=True)
def _clean_self_e2e_artifacts():
    cleanup_self_e2e()
    try:
        yield
    finally:
        cleanup_self_e2e()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        launch_kwargs = {"headless": True}
        if BROWSER_CHANNEL:
            launch_kwargs["channel"] = BROWSER_CHANNEL
        b = p.chromium.launch(**launch_kwargs)
        try:
            yield b
        finally:
            b.close()


@pytest.fixture()
def authed_page(browser):
    context = browser.new_context(viewport={"width": 1366, "height": 900})
    page = context.new_page()
    try:
        page.goto(f"{BASE_URL}/login", wait_until="networkidle")
        page.fill("#email", EMAIL)
        page.fill("#password", PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
        expect(page.locator("#wsBadge")).to_be_visible(timeout=15000)
        yield page
    finally:
        context.close()
