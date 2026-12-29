"""Helper bersama untuk Web automation Playwright: evidence screenshot & video MP4."""
from contextlib import contextmanager
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional


def _auto_video_stem() -> str:
    """Derive a clean MP4 filename stem from PYTEST_CURRENT_TEST."""
    raw = os.getenv("PYTEST_CURRENT_TEST", "")
    if "::" in raw:
        name = raw.split("::")[-1].split(" (", 1)[0].split("[", 1)[0].strip()
    else:
        name = "web_test"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name).strip("_")
    return safe or "web_test"


class _AutoVideoContext:
    """Proxy Playwright BrowserContext that converts recorded .webm to .mp4 on close()."""

    def __init__(self, ctx, vid_tmp: Path):
        self._ctx = ctx
        self._vid_tmp = vid_tmp
        self._converted = False

    def __getattr__(self, name):
        return getattr(self._ctx, name)

    def close(self, *args, **kwargs):
        videos = []
        if not self._converted:
            try:
                for pg in list(self._ctx.pages):
                    vid = getattr(pg, "video", None)
                    if vid is not None:
                        videos.append(vid)
            except Exception:
                pass
        try:
            return self._ctx.close(*args, **kwargs)
        finally:
            if not self._converted and videos:
                self._converted = True
                ev = evidence_dir()
                stem = _auto_video_stem()
                for idx, vid in enumerate(videos, 1):
                    try:
                        webm_path = Path(vid.path())
                    except Exception:
                        continue
                    out_name = f"{stem}.mp4" if idx == 1 else f"{stem}_{idx}.mp4"
                    save_playwright_video(webm_path, ev / out_name)
                    try:
                        if webm_path.is_file():
                            webm_path.unlink()
                    except OSError:
                        pass
                try:
                    self._vid_tmp.rmdir()
                except OSError:
                    pass


class _AutoVideoBrowser:
    """Proxy Playwright Browser that injects record_video_dir on new_context() automatically."""

    def __init__(self, browser):
        self._browser = browser

    def __getattr__(self, name):
        return getattr(self._browser, name)

    def new_context(self, *args, **kwargs):
        rec_video = os.getenv("MAHYRAI_EVIDENCE_VIDEO", "1") != "0"
        if rec_video and "record_video_dir" not in kwargs:
            vid_tmp = evidence_dir() / "_vid_tmp"
            vid_tmp.mkdir(parents=True, exist_ok=True)
            kwargs["record_video_dir"] = str(vid_tmp)
            kwargs.setdefault(
                "record_video_size",
                kwargs.get("viewport") or {"width": 1280, "height": 800},
            )
            ctx = self._browser.new_context(*args, **kwargs)
            return _AutoVideoContext(ctx, vid_tmp)
        return self._browser.new_context(*args, **kwargs)


def launch_web_browser(p, headless: bool = True, slow_mo: int = 200):
    """Luncurkan browser Web (Chrome atau Mozilla Firefox) sesuai env MAHYRAI_BROWSER / MAHYRAI_UDID."""
    udid = os.getenv("MAHYRAI_UDID", "").lower()
    browser_name = os.getenv("MAHYRAI_BROWSER", "").lower()
    sm = int(os.getenv("MAHYRAI_WEB_SLOW_MO", str(slow_mo)))
    if browser_name == "firefox" or udid == "web:firefox":
        browser = p.firefox.launch(headless=headless, slow_mo=sm)
    else:
        browser = p.chromium.launch(channel="chrome", headless=headless, slow_mo=sm)
    return _AutoVideoBrowser(browser)


def evidence_dir() -> Path:
    """Direktori evidence run aktif (atau explore/ jika dijalankan langsung)."""
    run_dir = os.getenv("MAHYRAI_RUN_DIR")
    ev = (Path(run_dir) / "evidence") if run_dir else Path("explore")
    ev.mkdir(parents=True, exist_ok=True)
    return ev


_OBSTACLE_SELECTORS = (
    # Popular CMP / cookie consent banners (Civic Cookie Control, OneTrust, Cookiebot, Didomi, CookieYes, Complianz, Osano)
    "#ccc-recommended-settings",
    "#ccc-close",
    "#onetrust-accept-btn-handler",
    "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll",
    "#CybotCookiebotDialogBodyButtonAccept",
    "#didomi-notice-agree-button",
    ".cky-btn-accept",
    ".cmplz-accept",
    ".osano-cm-accept-all",
    # Generic cookie / consent overlays
    "[id*='cookie' i] button:has-text('Accept all'), [class*='cookie' i] button:has-text('Accept all')",
    "[id*='cookie' i] button:has-text('Accept'), [class*='cookie' i] button:has-text('Accept')",
    "[id*='cookie' i] button:has-text('Allow all'), [class*='cookie' i] button:has-text('Allow all')",
    "[id*='cookie' i] button:has-text('Setuju'), [class*='cookie' i] button:has-text('Setuju')",
    "[id*='cookie' i] button:has-text('Terima'), [class*='cookie' i] button:has-text('Terima')",
    "[id*='consent' i] button:has-text('Accept'), [class*='consent' i] button:has-text('Accept')",
    "[role='dialog'] button:has-text('Accept all'), [role='dialog'] button:has-text('Allow all')",
    "[role='dialog'] button:has-text('I agree'), [role='dialog'] button:has-text('Accept')",
    "[role='dialog'] button[aria-label*='close' i], [role='dialog'] button[aria-label*='tutup' i]",
    "[role='dialog'] button:has-text('Tutup'), [role='dialog'] button:has-text('Nanti')",
    "[role='dialog'] button:has-text('Mengerti'), [role='dialog'] button:has-text('Setuju')",
    "[role='dialog'] button:has-text('Close')",
    # Generic modals / popups
    ".home-popup-overlay button",
    ".ReactModal__Overlay button[aria-label*='close' i], .ReactModal__Content button[aria-label*='close' i]",
    ".ReactModal__Overlay button:has-text('×'), .ReactModal__Content button:has-text('×')",
    "button[aria-label='Close'], button[aria-label='Tutup']",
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
                    loc.click(timeout=1500)
                    page.wait_for_timeout(350)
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


def wait_page_ready(page, timeout: int = 15000, settle_ms: int = 800) -> None:
    """Tunggu halaman selesai load (best-effort) & tutup obstacle/cookie banner (termasuk yang muncul terlambat)."""
    try:
        page.wait_for_load_state("load", timeout=min(timeout, 5000))
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=min(timeout, 3000))
    except Exception:
        pass
    closed = dismiss_web_obstacles(page)
    if settle_ms > 0:
        page.wait_for_timeout(settle_ms)
    if closed == 0:
        dismiss_web_obstacles(page)


def goto_and_wait(page, url: str, timeout: int = 30000, settle_ms: int = 800):
    """Buka URL (domcontentloaded agar tidak hang di tracker/websocket) lalu tunggu siap & tutup popup cookie."""
    resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    wait_page_ready(page, timeout=min(timeout, 10000), settle_ms=settle_ms)
    return resp


def save_playwright_video(webm_path: Path, mp4_out: Path) -> bool:
    """Konversi rekaman .webm Playwright ke .mp4 H.264 yuv420p."""
    if os.getenv("MAHYRAI_EVIDENCE_VIDEO", "1") == "0":
        return False
    ffmpeg = shutil.which("ffmpeg") or next(
        (c for c in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg") if Path(c).is_file()),
        None,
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


@contextmanager
def open_web_page(
    p,
    tc_code: str = "web_test",
    headless: bool = True,
    slow_mo: int = 200,
    viewport: Optional[dict] = None,
):
    """Buka halaman Playwright dengan auto-record video MP4 ke evidence/<tc_code>.mp4."""
    ev = evidence_dir()
    vp = viewport or {"width": 1280, "height": 800}
    rec_video = os.getenv("MAHYRAI_EVIDENCE_VIDEO", "1") != "0"
    browser = launch_web_browser(p, headless=headless, slow_mo=slow_mo)
    ctx_kwargs: dict = {"viewport": vp}
    vid_tmp: Optional[Path] = None
    if rec_video:
        vid_tmp = ev / "_vid_tmp"
        vid_tmp.mkdir(parents=True, exist_ok=True)
        ctx_kwargs["record_video_dir"] = str(vid_tmp)
        ctx_kwargs["record_video_size"] = vp
    context = browser.new_context(**ctx_kwargs)
    page = context.new_page()
    try:
        yield page
    finally:
        vid = None
        if rec_video:
            try:
                vid = page.video
            except Exception:
                vid = None
        try:
            context.close()
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
        if vid is not None:
            webm_path: Optional[Path] = None
            try:
                webm_path = Path(vid.path())
            except Exception:
                webm_path = None
            if webm_path is not None:
                safe = "".join(
                    c if c.isalnum() or c in "-_" else "_"
                    for c in (tc_code or "web_test")
                ).strip("_") or "web_test"
                save_playwright_video(webm_path, ev / f"{safe}.mp4")
                try:
                    if webm_path.is_file():
                        webm_path.unlink()
                except OSError:
                    pass
            if vid_tmp is not None:
                try:
                    vid_tmp.rmdir()
                except OSError:
                    pass
