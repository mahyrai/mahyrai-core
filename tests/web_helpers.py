"""Helper bersama untuk Web automation Playwright: evidence screenshot & video MP4."""
import os
import shutil
import subprocess
from pathlib import Path


def launch_web_browser(p, headless: bool = True, slow_mo: int = 200):
    """Luncurkan browser Web (Chrome atau Mozilla Firefox) sesuai env MAHYRAI_BROWSER / MAHYRAI_UDID."""
    udid = os.getenv("MAHYRAI_UDID", "").lower()
    browser_name = os.getenv("MAHYRAI_BROWSER", "").lower()
    sm = int(os.getenv("MAHYRAI_WEB_SLOW_MO", str(slow_mo)))
    if browser_name == "firefox" or udid == "web:firefox":
        return p.firefox.launch(headless=headless, slow_mo=sm)
    return p.chromium.launch(channel="chrome", headless=headless, slow_mo=sm)


def evidence_dir() -> Path:
    """Direktori evidence run aktif (atau explore/ jika dijalankan langsung)."""
    run_dir = os.getenv("MAHYRAI_RUN_DIR")
    ev = (Path(run_dir) / "evidence") if run_dir else Path("explore")
    ev.mkdir(parents=True, exist_ok=True)
    return ev


_OBSTACLE_SELECTORS = (
    ".home-popup-overlay button",
    ".ReactModal__Overlay button[aria-label*='close' i], .ReactModal__Content button[aria-label*='close' i]",
    ".ReactModal__Overlay button:has-text('×'), .ReactModal__Content button:has-text('×')",
    "[role='dialog'] button[aria-label*='close' i], [role='dialog'] button[aria-label*='tutup' i]",
    "[role='dialog'] button:has-text('Tutup'), [role='dialog'] button:has-text('Nanti')",
    "[role='dialog'] button:has-text('Mengerti'), [role='dialog'] button:has-text('Setuju')",
    "[role='dialog'] button:has-text('Accept'), [role='dialog'] button:has-text('Close')",
    "button[aria-label='Close'], button[aria-label='Tutup']",
    "[class*='cookie'] button:has-text('Accept'), [class*='cookie'] button:has-text('Setuju')",
    "[class*='popup'] button[class*='close'], [class*='modal'] button[class*='close']",
)


def dismiss_web_obstacles(page, max_passes: int = 3) -> int:
    """Tutup popup/modal/cookie/banner penghalang yang terlihat tanpa gagal jika tidak ada."""
    closed = 0
    for _ in range(max_passes):
        hit = False
        for sel in _OBSTACLE_SELECTORS:
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=200):
                    loc.click(timeout=1000)
                    page.wait_for_timeout(300)
                    closed += 1
                    hit = True
                    break
            except Exception:
                continue
        if not hit:
            break
    if closed:
        print(f"[web] menutup {closed} obstacle/popup", flush=True)
    return closed


def wait_page_ready(page, timeout: int = 15000, settle_ms: int = 500) -> None:
    """Tunggu halaman benar-benar selesai load (load + networkidle best-effort) & tutup obstacle."""
    try:
        page.wait_for_load_state("load", timeout=timeout)
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=min(timeout, 5000))
    except Exception:
        pass
    dismiss_web_obstacles(page)
    if settle_ms > 0:
        page.wait_for_timeout(settle_ms)


def goto_and_wait(page, url: str, timeout: int = 30000, settle_ms: int = 500):
    """Buka URL lalu tunggu sampai halaman selesai load sepenuhnya sebelum interaksi."""
    resp = page.goto(url, wait_until="load", timeout=timeout)
    wait_page_ready(page, timeout=min(timeout, 15000), settle_ms=settle_ms)
    return resp


def save_playwright_video(webm_path: Path, mp4_out: Path) -> bool:
    """Konversi rekaman .webm Playwright ke .mp4 H.264 yuv420p."""
    ffmpeg = shutil.which("ffmpeg") or (
        "/usr/bin/ffmpeg" if Path("/usr/bin/ffmpeg").is_file() else None
    )
    if not ffmpeg or not webm_path or not webm_path.is_file():
        return False
    res = subprocess.run(
        [
            ffmpeg, "-y", "-i", str(webm_path),
            "-vf", "scale=1280:-2", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20",
            "-movflags", "+faststart", str(mp4_out),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
    )
    return res.returncode == 0 and mp4_out.is_file()
