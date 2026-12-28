"""Unit tests for tests/mobile_helpers.py (offline, no live Appium device required)."""
from unittest.mock import MagicMock

import pytest

from tests import mobile_helpers as mh


def test_log_tc_format(capsys):
    mh.log_tc("TC-MOB-01", "Home screen visible", "Home screen rendered")
    out = capsys.readouterr().out.strip()
    assert out == "[TC] TC-MOB-01 | Expected: Home screen visible | Result: Home screen rendered"


def test_load_capabilities_preset_and_missing():
    caps = mh.load_capabilities("android_device")
    assert caps["platformName"] == "Android"
    assert caps["appium:automationName"] == "UiAutomator2"

    with pytest.raises(KeyError):
        mh.load_capabilities("nonexistent_preset")


def test_tap_if_present_and_dismiss_obstacles():
    el = MagicMock()
    el.is_displayed.return_value = True

    driver = MagicMock()
    driver.find_element.return_value = el

    assert mh.tap_if_present(driver, "id", "btn_allow", timeout=0.2) is True
    el.click.assert_called_once()

    driver_missing = MagicMock()
    driver_missing.find_element.side_effect = RuntimeError("not found")
    assert mh.tap_if_present(driver_missing, "id", "btn_missing", timeout=0.1) is False


def test_dismiss_mobile_obstacles_stops_after_hit():
    el = MagicMock()
    el.is_displayed.return_value = True
    calls = {"n": 0}

    def find_el(by, val):
        calls["n"] += 1
        if calls["n"] == 1:
            return el
        raise RuntimeError("gone")

    driver = MagicMock()
    driver.find_element.side_effect = find_el
    dismissed = mh.dismiss_mobile_obstacles(
        driver,
        locators=[("id", "allow_btn")],
        max_passes=3,
        per_locator_timeout=0.05,
    )
    assert dismissed == 1
    el.click.assert_called_once()


def test_scroll_down_and_hide_keyboard_safe():
    driver = MagicMock()
    driver.get_window_size.return_value = {"width": 1080, "height": 2400}

    mh.scroll_down(driver, duration_ms=400, ratio=0.5)
    driver.swipe.assert_called_once_with(540, 1800, 540, 600, 400)

    driver.hide_keyboard.side_effect = RuntimeError("keyboard not shown")
    mh.hide_keyboard_safe(driver)  # must not raise


def test_index_html_mobile_responsive_guards():
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="mobileDrawerBackdrop"' in html
    assert "100dvh" in html
    assert "env(safe-area-inset-bottom)" in html
    assert "min-height: 44px" in html
    assert ".chat .msg.ai table" in html
    assert "overflow-x: auto" in html
    assert "@media (max-width: 768px)" in html
    mobile_css = html.split("@media (max-width: 768px)", 1)[1].split("#toast {", 1)[0]
    assert "position: fixed;" in mobile_css
    assert "min-height: 44px" in mobile_css
    assert "min(82vw, 300px)" in mobile_css
