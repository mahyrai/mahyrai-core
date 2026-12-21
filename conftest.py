import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Optional

import pytest
from appium import webdriver
from appium.options.common import AppiumOptions

APPIUM_SERVER = os.getenv("APPIUM_SERVER", "http://127.0.0.1:4723")
CAPS_SET = os.getenv("CAPS", "android_device")
CAPS_FILE = Path(__file__).parent / "config" / "capabilities.json"

# Evidence — aktif kalau MAHYRAI_RUN_DIR di-set saat spawn pytest, baik oleh
# dashboard (app.py::_run_thread) maupun CLI (run_tc.sh). pytest polos tanpa
# env itu tidak menulis evidence supaya tidak mengotori repo.
EVIDENCE_DIR = Path(os.environ["MAHYRAI_RUN_DIR"]) / "evidence" \
    if os.getenv("MAHYRAI_RUN_DIR") else None
RECORD = os.getenv("MAHYRAI_RECORD", "1") != "0"

# Naikkan source bitrate (2 Mbps) agar encoder hardware (Samsung/Vivo) tidak
# pecah di frame awal saat transisi, lalu serahkan pengecilan ukuran ke ffmpeg
# (libx264 CRF 23, 720px) — tetap ±1–2 MB tapi teks/UI tajam dari detik pertama.
RECORD_BITRATE = int(os.getenv("MAHYRAI_RECORD_BITRATE", "2000000"))
RECORD_TIME_LIMIT = int(os.getenv("MAHYRAI_RECORD_TIME_LIMIT", "180"))
# Set MAHYRAI_RECORD_COMPRESS=0 untuk menyimpan video mentah.
RECORD_COMPRESS = os.getenv("MAHYRAI_RECORD_COMPRESS", "1") != "0"
RECORD_WIDTH = int(os.getenv("MAHYRAI_RECORD_WIDTH", "720"))
RECORD_CRF = os.getenv("MAHYRAI_RECORD_CRF", "23")

# Pre-flight — cek infra SEBELUM buat sesi Appium (±3 detik) supaya masalah
# lingkungan gagal cepat dengan pesan jelas, bukan timeout 60 dtk+ lalu FAILED.
# Nonaktif: MAHYRAI_PREFLIGHT=0.
PREFLIGHT = os.getenv("MAHYRAI_PREFLIGHT", "1") != "0"
AUTO_DEVICE = os.getenv("MAHYRAI_AUTO_DEVICE", "1") != "0"
DUMP_XML_ON_FAIL = os.getenv("MAHYRAI_DUMP_XML_ON_FAIL", "1") != "0"
DASHBOARD = os.getenv("MAHYRAI_DASHBOARD", "http://localhost:8000")


def _adb_bin() -> str:
    return (shutil.which("adb")
            or "/usr/bin/adb")


def _adb(*args, timeout=5):
    return subprocess.run([_adb_bin(), *args], capture_output=True, text=True,
                          timeout=timeout)


def _online_devices() -> list[str]:
    try:
        return [l.split()[0] for l in _adb("devices").stdout.splitlines()
                if l.strip() and l.strip().endswith("device")]
    except Exception:
        return []


def _ios_usb_udids() -> list[str]:
    if not shutil.which("idevice_id"):
        return []
    try:
        return [l.strip().split(" ", 1)[0] for l in subprocess.run(
            ["idevice_id", "-l"], capture_output=True, text=True, timeout=4
        ).stdout.splitlines() if l.strip()]
    except Exception:
        return []


def _ios_wifi_devices() -> list[dict]:
    """Deteksi iPhone yang terhubung lewat CoreDevice Wi-Fi (devicectl)."""
    if not shutil.which("xcrun"):
        return []
    out: list[dict] = []
    try:
        with tempfile.NamedTemporaryFile(suffix=".json") as f:
            subprocess.run(
                ["xcrun", "devicectl", "list", "devices", "--json-output", f.name],
                capture_output=True, text=True, timeout=12, check=True,
            )
            data = json.loads(Path(f.name).read_text())
        for d in data.get("result", {}).get("devices", []):
            conn = d.get("connectionProperties", {})
            if conn.get("tunnelState") != "connected":
                ident = d.get("identifier") or ""
                if not (
                    ident
                    and conn.get("pairingState") == "paired"
                    and conn.get("transportType") == "localNetwork"
                ):
                    continue
                try:
                    subprocess.run(
                        ["xcrun", "devicectl", "device", "info", "details", "--device", ident],
                        capture_output=True, text=True, timeout=5, check=True,
                    )
                except Exception:
                    continue
            udid = d.get("hardwareProperties", {}).get("udid") or ""
            name = d.get("deviceProperties", {}).get("name") or "iPhone"
            host = re.sub(r"[^A-Za-z0-9-]+", "-", name).strip("-") + ".local"
            if udid:
                out.append({"udid": udid, "name": name, "host": host})
    except Exception:
        pass
    return out


def _ensure_wifi_wda(udid: str, host: str) -> Optional[str]:
    """Pastikan WebDriverAgentRunner aktif di iPhone Wi-Fi, return http://<host>:8100."""
    url = f"http://{host}:8100"
    try:
        urllib.request.urlopen(url + "/status", timeout=2)
        return url
    except Exception:
        pass

    wda_proj = Path.home() / ".appium/node_modules/appium-xcuitest-driver/node_modules/appium-webdriveragent/WebDriverAgent.xcodeproj"
    if not wda_proj.exists() or not shutil.which("xcodebuild"):
        return None
    print(f"[wifi-ios] menyalakan WebDriverAgent di {host} ({udid})…", flush=True)
    proc = subprocess.Popen(
        [
            "xcodebuild", "test-without-building",
            "-project", str(wda_proj),
            "-scheme", "WebDriverAgentRunner",
            "-destination", f"id={udid}",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.time() + 25
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            urllib.request.urlopen(url + "/status", timeout=1.5)
            print(f"[wifi-ios] WebDriverAgent aktif di {url}", flush=True)
            return url
        except Exception:
            time.sleep(1)
    return None


def _preflight() -> Optional[str]:
    """Gagal cepat: Appium hidup? device adb online? HP tidak terkunci?

    Urutan: Appium /status → device (coba pulihkan sekali bila kosong) →
    keyguard. Mengembalikan udid override jika fallback ke device online lain
    dipakai, atau None jika memakai udid dari capabilities.json.
    """
    if not PREFLIGHT:
        return None
    # 1) Appium server hidup?
    try:
        urllib.request.urlopen(APPIUM_SERVER.rstrip("/") + "/status", timeout=3)
    except Exception:
        pytest.fail(f"[preflight] Appium tidak hidup di {APPIUM_SERVER} — "
                    "nyalakan dulu: appium", pytrace=False)

    # 2) Cek platform: iOS vs Android.
    caps = {}
    udid = ""
    platform = "android"
    try:
        caps = load_capabilities(CAPS_SET)
        udid = str(caps.get("appium:udid") or caps.get("udid") or "")
        platform = str(caps.get("platformName") or "Android").lower()
    except Exception:
        pass

    if platform == "ios":
        usb_devs = _ios_usb_udids()
        wifi_devs = _ios_wifi_devices() if not usb_devs else []
        ios_devs = usb_devs or [d["udid"] for d in wifi_devs]
        if udid and ios_devs and udid not in ios_devs:
            if AUTO_DEVICE:
                print(f"[preflight] iOS udid {udid} tidak terhubung → fallback ke {ios_devs[0]}", flush=True)
                return ios_devs[0]
            pytest.fail(f"[preflight] iPhone ({udid}) tidak terhubung via USB/Wi-Fi", pytrace=False)
        if not ios_devs and udid:
            pytest.fail("[preflight] tidak ada iPhone terhubung via USB/Wi-Fi (cek kabel/Wi-Fi & Trust)", pytrace=False)
        return None

    devs = _online_devices()
    if not ((udid in devs) if udid else bool(devs)):
        # pulihkan SEKALI: playbook dashboard (kalau hidup) + adb connect
        # untuk udid berbentuk host:port.
        try:
            urllib.request.urlopen(DASHBOARD + "/api/devices/reconnect",
                                   data=b"", timeout=15)
        except Exception:
            pass
        if ":" in udid:
            try:
                _adb("connect", udid, timeout=8)
            except Exception:
                pass
        devs = _online_devices()

    udid_override: Optional[str] = None
    if udid and udid not in devs:
        if AUTO_DEVICE and devs:
            udid_override = devs[0]
            print(f"[preflight] udid {udid} offline → fallback ke device online {udid_override}",
                  flush=True)
        else:
            pytest.fail(f"[preflight] device adb tidak online "
                        f"({udid}) — sambungkan HP, "
                        f"atau restart adb + sweep subnet lewat "
                        f"POST {DASHBOARD}/api/devices/reconnect",
                        pytrace=False)
    elif not devs:
        pytest.fail(f"[preflight] device adb tidak online "
                    f"(adb devices kosong) — sambungkan HP, "
                    f"atau restart adb + sweep subnet lewat "
                    f"POST {DASHBOARD}/api/devices/reconnect",
                    pytrace=False)

    # 3) Keyguard (HP terkunci PIN/pola) — unlock manual wajib.
    serial = udid_override or (udid if udid in devs else (devs[0] if devs else ""))
    try:
        w = _adb("-s", serial, "shell", "dumpsys", "window").stdout
        locked = ("mDreamingLockscreen=true" in w
                  or "mShowingLockscreen=true" in w)
    except Exception:
        locked = False
    if locked:
        pytest.fail("[preflight] HP terkunci (keyguard PIN/pola) — "
                    "unlock manual sekali di HP, lalu ulangi run",
                    pytrace=False)
    return udid_override


def _compress_video(src: Path) -> Path:
    """Kecilkan video evidence pakai ffmpeg. Gagal → file mentah dipakai apa adanya."""
    ffmpeg_bin = shutil.which("ffmpeg") or (
        "/usr/bin/ffmpeg" if Path("/usr/bin/ffmpeg").exists() else None
    )
    if not RECORD_COMPRESS or not ffmpeg_bin:
        return src
    out = src.with_name(src.stem + ".small.mp4")
    # screenrecord menyisipkan track "data" (timestamp) yang membuat muxer mp4
    # gagal → ambil stream video saja.
    cmd = [ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(src),
           "-map", "0:v:0",
           "-vf", f"scale={RECORD_WIDTH}:-2",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", RECORD_CRF,
           # screenrecord menulis fps metadata 90000/1 → muxer mp4 bisa gagal;
           # paksa CFR 30 fps supaya stabil.
           "-fps_mode", "cfr", "-r", "30",
           "-an", "-movflags", "+faststart", str(out)]
    try:
        subprocess.run(cmd, check=True, timeout=180)
        if out.exists() and out.stat().st_size:
            src.unlink()
            out.rename(src)
    except Exception as exc:
        print(f"[evidence] kompresi video gagal ({exc}) → simpan video mentah", flush=True)
        if out.exists():
            out.unlink()
    return src


def load_capabilities(name: str) -> dict:
    caps = json.loads(CAPS_FILE.read_text())
    if name not in caps:
        raise ValueError(f"Capability set '{name}' tidak ada di {CAPS_FILE}. "
                         f"Pilihan: {list(caps)}")
    selected = caps[name]
    # hapus nilai kosong (mis. udid "" = biarkan Appium pilih device sendiri)
    out = {k: v for k, v in selected.items() if v != ""}
    if os.getenv("MAHYRAI_UDID"):
        out["appium:udid"] = os.getenv("MAHYRAI_UDID")
        out.pop("udid", None)
    return out


def _evidence_path(test_name: str, ext: str) -> Path:
    assert EVIDENCE_DIR is not None
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", test_name).strip("_") or "test"
    return EVIDENCE_DIR / f"{safe}.{ext}"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Simpan hasil fase call di node, dibaca fixture driver saat teardown."""
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


def _open_driver_and_record():
    udid_override = _preflight()
    caps = load_capabilities(CAPS_SET)
    if udid_override:
        caps["appium:udid"] = udid_override
        caps.pop("udid", None)
    if str(caps.get("platformName") or "").lower() == "ios":
        target_udid = str(caps.get("appium:udid") or caps.get("udid") or "")
        if target_udid and target_udid not in _ios_usb_udids():
            wifi = next((d for d in _ios_wifi_devices() if d["udid"] == target_udid), None)
            if wifi:
                wda_url = _ensure_wifi_wda(wifi["udid"], wifi["host"])
                if wda_url:
                    caps.pop("appium:bundleId", None)
                    caps.pop("bundleId", None)
                    caps["appium:usePreinstalledWDA"] = True
                    caps["appium:webDriverAgentUrl"] = wda_url
                    caps["appium:wdaBaseUrl"] = wda_url
    options = AppiumOptions()
    options.load_capabilities(caps)
    plat = caps.get("platformName", "Android")
    used_udid = caps.get("appium:udid") or caps.get("udid") or "(auto)"
    dev_name = caps.get("appium:deviceName") or caps.get("deviceName") or "-"
    if str(plat).lower() == "android" and used_udid != "(auto)":
        try:
            model = _adb("-s", str(used_udid), "shell", "getprop", "ro.product.model", timeout=3).stdout.strip()
            if model:
                dev_name = model
        except Exception:
            pass
    app_id = caps.get("appium:appPackage") or caps.get("appium:bundleId") or "-"
    print(f"[device] platform={plat} | model={dev_name} | udid={used_udid} | caps={CAPS_SET} | app={app_id}", flush=True)
    drv = webdriver.Remote(APPIUM_SERVER, options=options)
    drv.implicitly_wait(10)

    recording = False
    if EVIDENCE_DIR is not None and RECORD:
        try:
            drv.start_recording_screen(
                timeLimit=RECORD_TIME_LIMIT,
                bitRate=RECORD_BITRATE,
                # videoSize sengaja TIDAK di-set → resolusi native device.
            )
            recording = True
            print(f"[evidence] recording mulai (bitRate={RECORD_BITRATE})", flush=True)
        except Exception as exc:  # recording tidak boleh menggagalkan test
            print(f"[evidence] recording gagal start: {exc}", flush=True)
    return drv, recording


def _save_fail_evidence(drv, node_name: str):
    if EVIDENCE_DIR is None:
        return
    try:
        png = _evidence_path(node_name, "png")
        drv.get_screenshot_as_file(str(png))
        print(f"[evidence] screenshot FAIL → {png.name}", flush=True)
    except Exception as exc:
        print(f"[evidence] screenshot gagal: {exc}", flush=True)
    if DUMP_XML_ON_FAIL:
        try:
            xml = _evidence_path(node_name, "xml")
            xml.write_text(drv.page_source, encoding="utf-8")
            print(f"[evidence] xml FAIL → {xml.name}", flush=True)
        except Exception as exc:
            print(f"[evidence] xml dump gagal: {exc}", flush=True)


def _stop_record_and_quit(drv, recording: bool, video_name: str):
    if EVIDENCE_DIR is not None and recording:
        try:
            raw = drv.stop_recording_screen()
            data = base64.b64decode(raw) if isinstance(raw, str) else raw
            if data:
                mp4 = _evidence_path(video_name, "mp4")
                mp4.write_bytes(data)
                raw_mb = len(data) / (1024 * 1024)
                mp4 = _compress_video(mp4)
                mb = mp4.stat().st_size / (1024 * 1024)
                print(f"[evidence] video → {mp4.name} "
                      f"({raw_mb:.1f} MB → {mb:.1f} MB)", flush=True)
            else:
                print("[evidence] video kosong (dilewati)", flush=True)
        except Exception as exc:
            print(f"[evidence] video gagal disimpan: {exc}", flush=True)
    drv.quit()


@pytest.fixture(scope="module")
def _suite_session(request):
    """Jika MAHYRAI_ONE_VIDEO=1, 1 sesi & 1 video dipakai bersama seluruh test di 1 file suite."""
    if os.getenv("MAHYRAI_ONE_VIDEO", "0") != "1":
        yield None
        return
    drv, recording = _open_driver_and_record()
    yield drv
    suite_name = Path(request.node.fspath).stem
    _stop_record_and_quit(drv, recording, suite_name)


@pytest.fixture(scope="function")
def driver(request, _suite_session):
    if _suite_session is not None:
        yield _suite_session
        if bool(getattr(getattr(request.node, "rep_call", None), "failed", False)):
            _save_fail_evidence(_suite_session, request.node.name)
        return

    drv, recording = _open_driver_and_record()
    yield drv
    if bool(getattr(getattr(request.node, "rep_call", None), "failed", False)):
        _save_fail_evidence(drv, request.node.name)
    _stop_record_and_quit(drv, recording, request.node.name)
