"""Shared helper for Mobile automation (Appium): waits, safe taps, obstacle dismissal, and TC logging."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional, Sequence

from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

CAPS_FILE = Path(__file__).resolve().parent.parent / "config" / "capabilities.json"

_DEFAULT_OBSTACLE_LOCATORS: tuple[tuple[str, str], ...] = (
    ("id", "com.android.permissioncontroller:id/permission_allow_foreground_only_button"),
    ("id", "com.android.permissioncontroller:id/permission_allow_button"),
    ("id", "com.android.permissioncontroller:id/permission_allow_one_time_button"),
    ("xpath", "//*[@text='Allow' or @text='While using the app' or @text='Izinkan' or @text='Saat aplikasi digunakan']"),
    ("xpath", "//*[@text='Tutup' or @text='Close' or @text='Nanti' or @text='Skip' or @text='Lewati']"),
)


def log_tc(tc_id: str, expected: str, result: str) -> None:
    """Emit structured [TC] validation log line parsed by runner.html."""
    print(f"[TC] {tc_id} | Expected: {expected} | Result: {result}", flush=True)


def get_appium_url(default: str = "http://127.0.0.1:4723") -> str:
    """Return active Appium server URL (honoring APPIUM_URL injected by device bridge)."""
    raw = (os.getenv("APPIUM_URL") or default).strip()
    return raw.rstrip("/")


def load_capabilities(
    caps_set: Optional[str] = None,
    caps_file: Optional[Path] = None,
) -> dict[str, Any]:
    """Load a capability preset from config/capabilities.json (default: env CAPS or android_device)."""
    target = caps_set or os.getenv("CAPS", "android_device")
    path = Path(caps_file) if caps_file else CAPS_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    if target not in data:
        raise KeyError(f"Capability preset '{target}' not found in {path}")
    return dict(data[target])


def wait_visible(driver: Any, by: str, value: str, timeout: float = 15.0) -> Any:
    """Wait until element is visible and return it."""
    return WebDriverWait(driver, timeout).until(
        EC.visibility_of_element_located((by, value))
    )


def wait_clickable(driver: Any, by: str, value: str, timeout: float = 15.0) -> Any:
    """Wait until element is clickable and return it."""
    return WebDriverWait(driver, timeout).until(
        EC.element_to_be_clickable((by, value))
    )


def tap_if_present(driver: Any, by: str, value: str, timeout: float = 2.0) -> bool:
    """Tap element if it becomes visible within timeout; return False without raising otherwise."""
    try:
        el = WebDriverWait(driver, timeout).until(
            EC.visibility_of_element_located((by, value))
        )
        el.click()
        return True
    except (TimeoutException, WebDriverException):
        return False
    except Exception:
        return False


def dismiss_mobile_obstacles(
    driver: Any,
    locators: Optional[Sequence[tuple[str, str]]] = None,
    max_passes: int = 3,
    per_locator_timeout: float = 0.6,
) -> int:
    """Best-effort dismissal of permission prompts, onboarding modals, or popups."""
    targets = locators or _DEFAULT_OBSTACLE_LOCATORS
    closed = 0
    for _ in range(max_passes):
        hit = False
        for by, value in targets:
            if tap_if_present(driver, by, value, timeout=per_locator_timeout):
                closed += 1
                hit = True
                break
        if not hit:
            break
    if closed:
        print(f"[mobile] dismissed {closed} obstacle(s)", flush=True)
    return closed


def scroll_down(driver: Any, duration_ms: int = 450, ratio: float = 0.6) -> None:
    """Scroll down the viewport by swiping vertically."""
    size = driver.get_window_size()
    w = int(size["width"])
    h = int(size["height"])
    x = w // 2
    start_y = int(h * (0.5 + ratio / 2))
    end_y = int(h * (0.5 - ratio / 2))
    driver.swipe(x, start_y, x, end_y, duration_ms)


def hide_keyboard_safe(driver: Any) -> None:
    """Hide soft keyboard if visible, ignoring errors when already hidden."""
    try:
        driver.hide_keyboard()
    except Exception:
        pass
