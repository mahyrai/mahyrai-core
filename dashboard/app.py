#!/usr/bin/env python3
"""mahyrAI Dashboard — server FastAPI untuk run test, lihat history, kelola config.

Jalankan dari root mahyrAI (dengan venv aktif):
    uvicorn dashboard.app:app --host 0.0.0.0 --port 8000
(--host 0.0.0.0 agar bisa dibuka dari iPhone satu Wi-Fi via http://<ip Mac>:8000)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent  # mahyrAI/
sys.path.insert(0, str(ROOT))
from db import (  # noqa: E402
    get_connection, reset_request_workspace, resolve_workspace,
    set_request_workspace, vars_for_run,
)
from dashboard import ai_harness, auth, cms, orchestrator, subscription  # noqa: E402
DASH = Path(__file__).resolve().parent
RUNS = DASH / "runs"
RUNS.mkdir(exist_ok=True)
AI_DIR = DASH / "ai"
AI_DIR.mkdir(exist_ok=True)
CAPS_FILE = ROOT / "config" / "capabilities.json"
KNOWN_DEVICES_FILE = ROOT / "data" / "known_devices.json"


def _load_known_devices() -> dict:
    if not KNOWN_DEVICES_FILE.exists():
        return {}
    try:
        data = json.loads(KNOWN_DEVICES_FILE.read_text())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _record_known_devices(online: list[dict]) -> dict:
    known = _load_known_devices()
    changed = False
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for d in online:
        if d.get("state") != "device" or not d.get("serial"):
            continue
        serial = d["serial"]
        entry = {
            "serial": serial,
            "model": d.get("model") or known.get(serial, {}).get("model") or "",
            "platform": d.get("platform") or "android",
            "last_seen": now,
        }
        if known.get(serial) != entry:
            known[serial] = entry
            changed = True
    if changed:
        try:
            KNOWN_DEVICES_FILE.parent.mkdir(parents=True, exist_ok=True)
            KNOWN_DEVICES_FILE.write_text(json.dumps(known, indent=2) + "\n")
        except Exception:
            pass
    return known
STATIC = DASH / "static"
SIDELOAD = ROOT / "sideload"
SIDELOAD.mkdir(exist_ok=True)

app = FastAPI(title="mahyrAI")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def workspace_and_admin_middleware(request: Request, call_next):
    path = request.url.path
    if (
        (path.startswith("/api/admin") and path != "/api/admin/auth")
        or (path == "/api/subscription" and request.method == "PUT")
    ):
        if not auth.is_admin_authorized(request):
            return JSONResponse({"detail": "Admin key required"}, status_code=401)

    ws = auth.workspace_from_request(request)
    if (
        auth.auth_required()
        and path.startswith("/api/")
        and not path.startswith("/api/auth")
        and not path.startswith("/api/admin")
        and path != "/api/health"
        and not ws
    ):
        return JSONResponse({"detail": "Workspace access key required"}, status_code=401)

    tok = set_request_workspace(ws)
    try:
        return await call_next(request)
    finally:
        reset_request_workspace(tok)


@app.get("/api/auth/me")
def auth_me(request: Request):
    sess = auth.get_session_user(request)
    ws = auth.workspace_from_request(request)
    return {
        "authenticated": bool(ws or sess),
        "user": sess,
        "workspace_id": ws or resolve_workspace(),
        "auth_required": auth.auth_required(),
        "admin_protected": bool(auth.admin_key_value()),
        "admin_authorized": auth.is_admin_authorized(request),
    }


@app.post("/api/auth/login")
def auth_login(body: dict):
    email = (body.get("email") or "").strip()
    password = body.get("password") or ""
    if email:
        user = auth.authenticate_user(email, password)
        if not user:
            raise HTTPException(401, "Invalid email or password")
        token = auth.create_session(user)
        resp = JSONResponse({"ok": True, "workspace_id": user["workspace_id"], "role": user["role"], "email": user["email"]})
        resp.set_cookie(auth.SESSION_COOKIE, token, httponly=True, samesite="lax", path="/", max_age=auth.SESSION_TTL_SEC)
        return resp

    key = (body.get("access_key") or "").strip()
    ws = auth.lookup_workspace_by_key(key)
    if not ws:
        raise HTTPException(401, "Invalid credentials")
    resp = JSONResponse({"ok": True, "workspace_id": ws, "role": "user"})
    resp.set_cookie(auth.WS_COOKIE, key, httponly=True, samesite="lax", path="/")
    return resp


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.delete_session(request.cookies.get(auth.SESSION_COOKIE) or "")
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.SESSION_COOKIE, path="/")
    resp.delete_cookie(auth.WS_COOKIE, path="/")
    resp.delete_cookie(auth.ADMIN_COOKIE, path="/")
    return resp


@app.post("/api/admin/auth")
def admin_auth_login(body: dict):
    expected = auth.admin_key_value()
    provided = (body.get("admin_key") or "").strip()
    if expected and provided != expected:
        raise HTTPException(401, "Invalid admin key")
    resp = JSONResponse({"ok": True})
    if provided:
        resp.set_cookie(auth.ADMIN_COOKIE, provided, httponly=True, samesite="lax", path="/")
    return resp

live: dict[str, dict] = {}  # run_id -> {"lines": list[str], "done": bool}
ai_live: dict[str, dict] = {}  # session_id -> {"lines": list[dict], "done": bool}

# sesi AI berstatus "running" sisa proses server sebelumnya = yatim (proses
# agy-nya sudah mati) → tandai error supaya tidak memblokir sesi baru (409)
ai_harness.recover_orphaned_sessions(AI_DIR)


# ---------- UI ----------
@app.get("/login")
def login_page():
    return FileResponse(STATIC / "login.html")


@app.get("/")
def index(request: Request):
    if auth.auth_required() and not auth.workspace_from_request(request):
        return RedirectResponse("/login?next=/", status_code=302)
    return FileResponse(STATIC / "index.html")


@app.get("/admin")
def admin_cms(request: Request):
    if not auth.is_admin_authorized(request):
        return RedirectResponse("/login?next=/admin", status_code=302)
    return FileResponse(STATIC / "admin.html")


@app.get("/db")
def db_viewer(request: Request):
    if not auth.is_admin_authorized(request):
        return RedirectResponse("/login?next=/db", status_code=302)
    return FileResponse(STATIC / "db.html")


@app.get("/axis")
def axis_runner():
    return FileResponse(STATIC / "axis.html")


@app.get("/bank")
def scenario_bank():
    return FileResponse(STATIC / "bank.html")


@app.get("/runner")
def runner_legacy():
    return FileResponse(STATIC / "runner.html")


@app.get("/m/{module_name}")
def module_page(module_name: str, request: Request):
    if auth.auth_required() and not auth.workspace_from_request(request):
        return RedirectResponse(f"/login?next=/m/{module_name}", status_code=302)
    return FileResponse(STATIC / "module.html")


TASKBOARD_DIR = ROOT.parent / "mahyrai-taskboard"
JOURNEY_DIR = ROOT.parent / "mahyrai-journey"


@app.get("/tasks")
def taskboard_page():
    return FileResponse(TASKBOARD_DIR / "index.html")


@app.get("/journey")
def journey_page():
    return FileResponse(JOURNEY_DIR / "index.html")


@app.get("/api/health")
def health_check():
    """Laporkan kesiapan dependency runtime (adb, ffmpeg, appium, agy, playwright, PIL)."""
    import importlib.util
    import socket

    def _port_open(host: str, port: int) -> bool:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return True
        except OSError:
            return False

    return {
        "ok": True,
        "deps": {
            "adb": bool(shutil.which("adb") or Path("/usr/bin/adb").is_file()),
            "ffmpeg": bool(shutil.which("ffmpeg") or Path("/usr/bin/ffmpeg").is_file()),
            "agy": bool(shutil.which("agy") or Path(ai_harness.AGY_BIN).is_file()),
            "pillow": importlib.util.find_spec("PIL") is not None,
            "playwright": importlib.util.find_spec("playwright") is not None,
            "appium_port_4723": _port_open("127.0.0.1", 4723),
        },
    }


# ---------- Test discovery ----------
@app.get("/api/tests")
def list_tests():
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "tests/"],
        cwd=ROOT, capture_output=True, text=True,
    )
    tests = sorted({l.strip() for l in proc.stdout.splitlines() if "::" in l})
    return {"tests": tests}


# ---------- Devices ----------
def _adb() -> str:
    import shutil
    return (shutil.which("adb")
            or "/usr/bin/adb")


@app.get("/api/devices")
def list_devices(platform: Optional[str] = None):
    import shutil
    plat = (platform or "").lower()
    want_android = plat in ("", "android")
    want_ios = plat in ("", "ios")
    devices = []
    if want_android:
        proc = subprocess.run([_adb(), "devices", "-l"], capture_output=True, text=True)
        for line in proc.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
            devices.append({"serial": serial, "model": model, "state": state, "platform": "android"})

    if want_ios:
        idevice_id = shutil.which("idevice_id") or "/usr/bin/idevice_id"
        ios_found: list[tuple[str, str]] = []  # [(udid, name)]
        seen_udids: set[str] = set()
        if Path(idevice_id).exists():
            try:
                ios_out = subprocess.run([idevice_id, "-l"], capture_output=True, text=True, timeout=3).stdout
                for u in ios_out.splitlines():
                    u = u.strip().split(" ", 1)[0]
                    if u and u not in seen_udids:
                        seen_udids.add(u)
                        ios_found.append((u, ""))
            except Exception:
                pass
        if not ios_found and shutil.which("xcrun"):
            try:
                import tempfile as _tf
                with _tf.NamedTemporaryFile(suffix=".json") as f:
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
                                capture_output=True, text=True, timeout=12, check=True,
                            )
                        except Exception:
                            continue
                    u = d.get("hardwareProperties", {}).get("udid") or ""
                    n = d.get("deviceProperties", {}).get("name") or ""
                    if u and u not in seen_udids:
                        seen_udids.add(u)
                        ios_found.append((u, n))
            except Exception:
                pass
        if ios_found:
            cfg_name = ""
            try:
                cfg_name = json.loads(CAPS_FILE.read_text()).get("ios_device", {}).get("appium:deviceName", "")
            except Exception:
                pass
            for udid, name in ios_found:
                devices.append({
                    "serial": udid,
                    "model": name or cfg_name or "iPhone",
                    "state": "device",
                    "platform": "ios",
                })
    known_map = _record_known_devices(devices)
    return {"devices": devices, "known": list(known_map.values())}


@app.post("/api/devices/reconnect")
def reconnect_devices():
    """Playbook reconnect HP: refresh adb server → mDNS auto-connect →
    konek langsung ke ip:port udid di capabilities.json → port-scan IP
    kalau semua gagal. Mengembalikan daftar device akhir + log langkah."""
    import concurrent.futures
    import re
    import socket

    adb = _adb()
    log = []

    def run(cmd, timeout=40):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return ((p.stdout or "") + (p.stderr or "")).strip()
        except Exception as e:
            return f"ERR {e}"

    def current_state():
        out = subprocess.run([adb, "devices"], capture_output=True, text=True).stdout
        return [l.split()[0] for l in out.splitlines()[1:]
                if len(l.split()) >= 2 and l.split()[1] == "device"]

    # 0) server adb fresh + beri jeda 1.5s agar mDNS daemon menerima broadcast HP
    run([adb, "kill-server"]); run([adb, "start-server"])
    time.sleep(1.5)

    # 1) mDNS: service _adb-tls-connect yang diiklankan HP (utamakan IP:PORT)
    mdns = run([adb, "mdns", "services"])
    for addr in re.findall(r"_adb-tls-connect\._tcp\s+(\d+\.\d+\.\d+\.\d+:\d+)", mdns):
        log.append(f"mdns {addr}: {run([adb, 'connect', addr])}")
    # Fallback macOS native dns-sd (sering menemukan HP saat `adb mdns services` kosong)
    if shutil.which("dns-sd"):
        try:
            p = subprocess.Popen(
                ["dns-sd", "-B", "_adb-tls-connect._tcp", "local."],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                bout, _ = p.communicate(timeout=2.5)
            except subprocess.TimeoutExpired:
                p.kill()
                bout, _ = p.communicate()
            instances = sorted(set(re.findall(r"_adb-tls-connect\._tcp\.\s+(\S+)", bout)))
            for inst in instances:
                lp = subprocess.Popen(
                    ["dns-sd", "-L", inst, "_adb-tls-connect._tcp", "local."],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                try:
                    lout, _ = lp.communicate(timeout=2.5)
                except subprocess.TimeoutExpired:
                    lp.kill()
                    lout, _ = lp.communicate()
                m_host = re.search(r"can be reached at\s+(\S+?):(\d+)", lout)
                if m_host:
                    host, port = m_host.group(1).rstrip("."), m_host.group(2)
                    try:
                        ip = socket.gethostbyname(host)
                    except Exception:
                        ip = host
                    res = run([adb, "connect", f"{ip}:{port}"])
                    log.append(f"dns-sd {inst} ({ip}:{port}): {res}")
        except Exception as e:
            log.append(f"dns-sd ERR: {e}")
    if not current_state():
        for name in re.findall(r"(\S+\._adb-tls-connect\._tcp)", mdns):
            log.append(f"mdns {name}: {run([adb, 'connect', name])}")

    # 2) ip:port dari udid di capabilities.json + data/known_devices.json
    known = {}
    try:
        for c in json.loads(CAPS_FILE.read_text()).values():
            m = re.match(r"^(\d+\.\d+\.\d+\.\d+):(\d+)$", str(c.get("appium:udid", "")))
            if m:
                known.setdefault(m.group(1), set()).add(int(m.group(2)))
    except Exception:
        pass
    for kd in _load_known_devices().values():
        if kd.get("platform") == "android":
            m = re.match(r"^(\d+\.\d+\.\d+\.\d+):(\d+)$", str(kd.get("serial", "")))
            if m:
                known.setdefault(m.group(1), set()).add(int(m.group(2)))
    def port_open(ip, port, to=0.4):
        s = socket.socket(); s.settimeout(to)
        try:
            return s.connect_ex((ip, port)) == 0
        finally:
            s.close()

    for ip, ports in known.items():
        for p in sorted(ports):
            if port_open(ip, p):
                log.append(f"known {ip}:{p}: {run([adb, 'connect', f'{ip}:{p}'])}")
            else:
                log.append(f"known {ip}:{p}: port tidak terbalas (HP mati/tidur?) — skip adb connect")

    # 3) kalau masih kosong: port-scan tiap IP yang dikenal
    if not current_state():
        def host_alive(ip):
            if port_open(ip, 5555) or port_open(ip, 42235):
                return True
            return subprocess.run(["ping", "-c", "1", "-W", "1000", ip],
                                  capture_output=True).returncode == 0

        def scan(ip):
            found = []
            def chk(port):
                s = socket.socket(); s.settimeout(0.2)
                try:
                    if s.connect_ex((ip, port)) == 0:
                        found.append(port)
                finally:
                    s.close()
            with concurrent.futures.ThreadPoolExecutor(400) as ex:
                list(ex.map(chk, list(range(5500, 5600)) + list(range(30000, 65536))))
            return sorted(found)
        for ip in known:
            if not host_alive(ip):
                log.append(f"scan {ip}: host tidak merespons (ping+port probe gagal) — "
                           f"skip full scan; bangunkan HP / nyalakan wireless debugging")
                continue
            for p in scan(ip):
                log.append(f"scan {ip}:{p}: {run([adb, 'connect', f'{ip}:{p}'])}")

    # 4) dedup transport (mis. ip:5555 + ip:42235 + mdns nama) — utamakan udid caps
    want = {f"{ip}:{p}" for ip, ps in known.items() for p in ps}
    state = current_state()
    keep = next((s for s in state if s in want), state[0] if state else None)
    for s in state:
        if s != keep:
            log.append(f"dedup: disconnect {s}: {run([adb, 'disconnect', s])}")

    result = list_devices()
    return {**result, "log": log}


# ---------- Sideload APK / IPA (upload → install ke device) ----------
SIDELOAD_EXTS = {".apk", ".apks", ".xapk", ".ipa"}
APK_MAX = 500 * 1024 * 1024  # 500 MB


def _sideload_files() -> list[dict]:
    out = []
    for p in sorted(SIDELOAD.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.suffix.lower() in SIDELOAD_EXTS and p.is_file():
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size,
                        "mtime": st.st_mtime})
    return out


@app.get("/api/sideload")
def list_sideload():
    return {"files": _sideload_files()}


@app.post("/api/sideload", status_code=201)
async def upload_sideload(file: UploadFile = File(...)):
    name = Path(file.filename or "").name  # basename saja — anti path traversal
    if Path(name).suffix.lower() not in SIDELOAD_EXTS:
        raise HTTPException(400, "Hanya file .apk/.apks/.xapk/.ipa")
    dest = SIDELOAD / name
    written = 0
    with open(dest, "wb") as f:
        while chunk := await file.read(1024 * 1024):
            written += len(chunk)
            if written > APK_MAX:
                f.close(); dest.unlink(missing_ok=True)
                raise HTTPException(413, "File lebih besar dari 500 MB")
            f.write(chunk)
    return {"name": name, "size": written}


@app.delete("/api/sideload/{name}")
def delete_sideload(name: str):
    p = SIDELOAD / Path(name).name
    if not p.exists() or p.suffix.lower() not in SIDELOAD_EXTS:
        raise HTTPException(404, "File tidak ditemukan")
    p.unlink()
    return {"deleted": p.name}


@app.post("/api/sideload/rename")
def rename_sideload(body: dict = Body(...)):
    old = Path(str(body.get("old", ""))).name
    new = Path(str(body.get("new", ""))).name
    if not new or new.startswith(".") or Path(new).suffix.lower() not in SIDELOAD_EXTS:
        raise HTTPException(400, "Nama baru tidak valid")
    src = SIDELOAD / old
    dst = SIDELOAD / new
    if not src.exists():
        raise HTTPException(404, "File lama tidak ditemukan")
    if dst.exists() and dst.name != src.name:
        raise HTTPException(409, "Nama baru sudah digunakan")
    src.rename(dst)
    return {"old": old, "new": dst.name}


@app.post("/api/sideload/install")
def install_sideload(body: dict = Body(...)):
    """Install APK dari sideload/ ke device Android yang terkoneksi (adb install -r)."""
    name = Path(str(body.get("file", ""))).name
    p = SIDELOAD / name
    if not p.exists() or p.suffix.lower() not in SIDELOAD_EXTS:
        raise HTTPException(404, "File tidak ditemukan di sideload/")
    if p.suffix.lower() == ".ipa":
        raise HTTPException(400, "Install .ipa belum didukung — upload hanya untuk penyimpanan")
    # device target = yang state 'device' pertama (sama pola reconnect)
    devs = list_devices()["devices"]
    target = next((d["serial"] for d in devs if d["state"] == "device"), None)
    if not target:
        raise HTTPException(409, "Tidak ada device terkoneksi — klik ↻ reconnect dulu")
    proc = subprocess.run(
        [_adb(), "-s", target, "install", "-r", str(p)],
        capture_output=True, text=True, timeout=600)
    out = (proc.stdout + proc.stderr).strip()
    ok = proc.returncode == 0 and "Success" in out
    return {"ok": ok, "device": target, "output": out.splitlines()[-1] if out else "",
            "raw": out}


# ---------- Runs ----------
class RunRequest(BaseModel):
    tests: list[str] = []
    caps: str = "android_device"
    code: Optional[str] = None          # TC yang di-run (biar test data-nya pas)
    vars: Optional[dict] = None         # override test data dari UI (opsional)
    udid: Optional[str] = None          # override target device udid (bila >1 device online)


def _run_test_data(req: RunRequest) -> dict:
    """Test data (vars) untuk satu run.

    Prioritas: req.vars (nilai langsung dari UI) → vars TC di DB (req.code,
    fallback cocokkan pytest_path). Var berawalan '_' (mis. _precondition)
    bukan data test, jadi tidak ikut.
    """
    if req.vars:
        return {str(k): "" if v is None else str(v)
                for k, v in req.vars.items() if not str(k).startswith("_")}
    return vars_for_run(req.code, req.tests)



def _parse_results(xml_path: Path) -> dict:
    if not xml_path.exists():
        return {}
    root = ET.parse(xml_path).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    if suite is None:
        return {}
    total = int(suite.get("tests", 0))
    failed = int(suite.get("failures", 0))
    errors = int(suite.get("errors", 0))
    skipped = int(suite.get("skipped", 0))
    return {
        "total": total, "failed": failed, "errors": errors,
        "skipped": skipped, "passed": total - failed - errors - skipped,
    }


def _per_test_results(xml_path: Path) -> dict:
    """{nodeid: PASSED|FAILED|ERROR|SKIPPED} dari junit xml.

    nodeid = "tests/test_login.py::test_login" — disamakan dengan format
    pytest_path di DB, dipakai untuk mencocokkan TC scenario dengan hasil run.
    Catatan: junit `classname` = modul titik TANPA ekstensi (`tests.test_login`),
    untuk test fungsi polos → path file = classname titik→garis + ".py".
    """
    results = {}
    if not xml_path.exists():
        return results
    root = ET.parse(xml_path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    for suite in suites:
        for tc in suite.findall("testcase"):
            segs = (tc.get("classname") or "").split(".")
            # kelas uji: segmen terakhir classname dimulai "Test"
            cls_name = segs.pop() if segs and segs[-1].startswith("Test") else ""
            module = "/".join(segs)
            nodeid = f"{module}.py::{cls_name}::{tc.get('name')}" if cls_name \
                else f"{module}.py::{tc.get('name')}"
            if tc.find("failure") is not None:
                status = "FAILED"
            elif tc.find("error") is not None:
                status = "ERROR"
            elif tc.find("skipped") is not None:
                status = "SKIPPED"
            else:
                status = "PASSED"
            results[nodeid] = status
    return results


# ---------- Riwayat pass per TC (disk scan dashboard/runs) ----------
def _passed_tc_paths() -> set:
    """Path file pytest yang pernah berstatus PASSED (per-testcase, dari
    result.xml semua run). Tidak ada tabel runs di DB — sumbernya file."""
    passed = set()
    if not RUNS.exists():
        return passed
    for d in RUNS.iterdir():
        if not d.is_dir():
            continue
        for nodeid, status in _per_test_results(d / "result.xml").items():
            if status == "PASSED":
                passed.add(nodeid.split("::", 1)[0])
    return passed


def _last_run_by_file() -> dict:
    """Run TERAKHIR per file pytest: {path: {id, status, started, duration}}.

    Scan dashboard/runs/* dari nama folder terbaru (format YYYYMMDD-HHMMSS-…).
    Status = status testcase di result.xml run itu. Run yang tidak punya
    result.xml (masih jalan / gagal start) dilewati.
    """
    out = {}
    if not RUNS.exists():
        return out
    run_dirs = sorted((d for d in RUNS.iterdir() if d.is_dir()), reverse=True)
    for d in run_dirs:
        results = _per_test_results(d / "result.xml")
        if not results:
            continue
        meta = {}
        if (d / "meta.json").exists():
            try:
                meta = json.loads((d / "meta.json").read_text())
            except Exception:
                meta = {}
        for nodeid, status in results.items():
            f = nodeid.split("::", 1)[0]
            if f in out:
                continue
            out[f] = {
                "id": d.name,
                "status": status,
                "started": meta.get("started"),
                "duration": meta.get("duration"),
            }
    return out


def _run_thread(run_id: str, req: RunRequest, rdir: Path, data: dict):
    buf = live[run_id]
    env = {**os.environ, "CAPS": req.caps, "PYTHONUNBUFFERED": "1",
           # conftest menaruh evidence (screenshot fail + screen recording)
           # ke folder run ini.
           "MAHYRAI_RUN_DIR": str(rdir)}
    if "::" not in ((req.tests or [""])[0]) or str(req.code or "").startswith("MYXL-SUITE-"):
        env["MAHYRAI_ONE_VIDEO"] = "1"
    if req.udid:
        env["MAHYRAI_UDID"] = req.udid
    if data:
        # test baca lewat tests/tcdata.py → data bisa diganti dari dashboard
        env["TC_VARS"] = json.dumps(data, ensure_ascii=False)
        env.update({f"TC_{k.upper()}": v for k, v in data.items()})
    cmd = [
        sys.executable, "-u", "-m", "pytest", "-v", "-s", "--color=no",
        "-p", "no:cacheprovider", "-x",
        f"--junitxml={rdir / 'result.xml'}",
        *(req.tests or ["tests/"]),
    ]
    started = time.time()
    ws = resolve_workspace()
    with open(rdir / "output.log", "w") as logf:
        proc = subprocess.Popen(
            cmd, cwd=ROOT,
            env={**env, "WORKSPACE_ID": ws},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        for line in proc.stdout:
            buf["lines"].append(line)
            logf.write(time.strftime("[%H:%M:%S] ") + line)
            logf.flush()
        proc.wait()
    res = _parse_results(rdir / "result.xml")
    status = "error" if not res else ("failed" if res["failed"] or res["errors"] else "passed")
    meta = {
        "id": run_id, "caps": req.caps, "tests": req.tests, "code": req.code,
        "vars": data, "workspace_id": ws,
        "started": started, "duration": round(time.time() - started, 2),
        "status": status, **res,
    }
    (rdir / "meta.json").write_text(json.dumps(meta, indent=2))
    buf["done"] = True


def _load_meta(rdir: Path):
    try:
        return json.loads((rdir / "meta.json").read_text())
    except Exception:
        return None


@app.post("/api/runs", status_code=201)
def start_run(req: RunRequest):
    for d in RUNS.iterdir():
        m = _load_meta(d) if d.is_dir() else None
        # guard 409 hanya menilai run di workspace ini — run workspace lain
        # tidak memblokir workspace ini (anti-IDOR sekaligus)
        if m and m.get("status") == "running" \
                and m.get("workspace_id", "default") == resolve_workspace():
            raise HTTPException(409, "Masih ada run yang berjalan")
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    rdir = RUNS / run_id
    rdir.mkdir()
    data = _run_test_data(req)
    (rdir / "meta.json").write_text(json.dumps({
        "id": run_id, "caps": req.caps, "tests": req.tests,
        "code": req.code, "vars": data,
        "workspace_id": resolve_workspace(),
        "started": time.time(), "status": "running",
    }, indent=2))
    live[run_id] = {"lines": [], "done": False}
    threading.Thread(target=_run_thread, args=(run_id, req, rdir, data), daemon=True).start()
    return {"run_id": run_id}


@app.get("/api/runs")
def list_runs(tests: Optional[str] = None):
    """Daftar run. `tests` (opsional, koma) = filter pytest path per TC,
    mis. /api/runs?tests=tests/test_login.py → hanya run yang menjalankan
    file itu. Dipakai tab History di /runner (history per TC)."""
    wanted_exact: set[str] = set()
    wanted_files: set[str] = set()
    if tests:
        for raw_t in tests.split(","):
            t = raw_t.strip()
            if not t:
                continue
            if "::" in t:
                wanted_exact.add(t)
            else:
                wanted_files.add(t)
    runs = []
    ws = resolve_workspace()
    for d in sorted(RUNS.iterdir(), reverse=True):
        if d.is_dir():
            m = _load_meta(d)
            if not m:
                continue
            if m.get("workspace_id", "default") != ws:
                continue
            if wanted_exact or wanted_files:
                m_tests = m.get("tests") or []
                wanted_exact_files = {we.split("::", 1)[0] for we in wanted_exact}
                hit = any(
                    mt in wanted_exact
                    or mt.split("::", 1)[0] in wanted_files
                    or ("::" not in mt and mt in wanted_exact_files)
                    for mt in m_tests
                )
                if not hit:
                    continue
            runs.append(m)
    return {"runs": runs}


@app.get("/api/runs/{run_id}")
def run_detail(run_id: str):
    rdir = RUNS / run_id
    if not rdir.exists():
        raise HTTPException(404, "Run tidak ditemukan")
    meta = _load_meta(rdir) or {}
    # anti-IDOR: run milik workspace lain dianggap tidak ada
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Run tidak ditemukan")
    if (rdir / "output.log").exists():
        log = (rdir / "output.log").read_text()
    elif run_id in live:
        log = "".join(live[run_id]["lines"])
    else:
        log = ""
    return {"meta": meta, "log": log}


# ---------- Evidence ----------
EVIDENCE_KINDS = {".png": "image", ".jpg": "image", ".jpeg": "image",
                  ".mp4": "video", ".webm": "video"}


def _evidence_dir(run_id: str) -> Path:
    rdir = RUNS / run_id
    if not rdir.is_dir():
        raise HTTPException(404, "Run tidak ditemukan")
    # anti-IDOR: run milik workspace lain dianggap tidak ada (404, bukan 403 —
    # jangan konfirmasi keberadaan ID ke pemilik workspace lain)
    meta = _load_meta(rdir) or {}
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Run tidak ditemukan")
    return rdir / "evidence"


@app.get("/api/runs/{run_id}/evidence")
def list_evidence(run_id: str):
    """Daftar file bukti milik satu run (video dulu, lalu screenshot)."""
    evdir = _evidence_dir(run_id)
    files = []
    if evdir.is_dir():
        for p in evdir.iterdir():
            kind = EVIDENCE_KINDS.get(p.suffix.lower())
            if not p.is_file() or not kind:
                continue
            files.append({
                "name": p.name,
                "kind": kind,
                "size": p.stat().st_size,
                "mtime": p.stat().st_mtime,
                "url": f"/api/runs/{run_id}/evidence/{p.name}",
            })
    files.sort(key=lambda f: (f["kind"] != "video", f["name"]))
    return {"files": files}


@app.api_route("/api/runs/{run_id}/evidence/{file_name}", methods=["GET", "HEAD"])
def get_evidence(run_id: str, file_name: str):
    evdir = _evidence_dir(run_id)
    if Path(file_name).name != file_name:
        raise HTTPException(404, "File tidak ditemukan")
    path = evdir / file_name
    if not path.is_file():
        raise HTTPException(404, "File tidak ditemukan")
    return FileResponse(path)


@app.get("/api/runs/{run_id}/stream")
def stream_run(run_id: str):
    def gen():
        buf = live.get(run_id)
        if buf is None:
            yield "event: done\ndata: {}\n\n"
            return
        sent = 0
        while True:
            while sent < len(buf["lines"]):
                yield f"data: {json.dumps(buf['lines'][sent])}\n\n"
                sent += 1
            if buf["done"]:
                yield "event: done\ndata: {}\n\n"
                return
            time.sleep(0.3)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


# ---------- AI (agy headless via dashboard/ai_harness.py) ----------
MEDIA = AI_DIR / "media"
MEDIA.mkdir(exist_ok=True)


class AIRequest(BaseModel):
    prompt: str
    media: list[str] = []  # nama file di MEDIA (hasil upload)
    model: Optional[str] = None
    effort: Optional[str] = None
    run_id: Optional[str] = None  # "latest" | "latest_failed" | <run_id>


@app.get("/api/ai/run-context")
def get_ai_run_context(run_id: Optional[str] = "latest_failed"):
    ctx = ai_harness.build_run_context(RUNS, run_id)
    if not ctx and run_id == "latest_failed":
        ctx = ai_harness.build_run_context(RUNS, "latest")
    return {"context": ctx}


def _check_media(media: list[str]):
    for m in media:
        if Path(m).name != m or not (MEDIA / m).exists():
            raise HTTPException(400, f"Lampiran tidak valid: {m}")


@app.post("/api/ai/media", status_code=201)
async def upload_ai_media(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ai_harness.MEDIA_EXTS:
        raise HTTPException(400, f"Tipe file tidak didukung: {ext or '(tanpa ekstensi)'}")
    data = await file.read()
    if len(data) > ai_harness.MEDIA_MAX:
        raise HTTPException(400, "File terlalu besar (maks 10 MB)")
    base = Path(file.filename or "lampiran").stem
    base = "".join(c if c.isalnum() or c in "-_" else "_" for c in base)[:40]
    name = f"{uuid.uuid4().hex[:8]}_{base or 'media'}{ext}"
    (MEDIA / name).write_bytes(data)
    return {"stored": name, "name": file.filename}


@app.get("/api/ai/media/{name}")
def get_ai_media(name: str):
    p = MEDIA / Path(name).name  # basename saja — anti path traversal
    if not p.exists():
        raise HTTPException(404, "Media tidak ditemukan")
    return FileResponse(p)


@app.get("/api/subscription")
def get_subscription_info():
    return subscription.get_subscription(resolve_workspace())


@app.put("/api/subscription")
def update_subscription_tier(body: dict):
    tier = (body.get("tier") or "").strip().lower()
    reset_usage = bool(body.get("reset_usage", False))
    try:
        return subscription.set_workspace_tier(resolve_workspace(), tier, reset_usage=reset_usage)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


# ---------- Super-User CMS (/admin + /api/admin/*) ----------
@app.get("/api/admin/overview")
def admin_overview():
    workspaces = cms.list_workspaces_with_subs()
    models = cms.list_models(include_disabled=True)
    sessions = []
    for d in sorted(AI_DIR.iterdir(), reverse=True):
        if d.is_dir():
            m = _load_meta(d)
            if m:
                sessions.append(m)
    total_tokens = sum(w["tokens_used"] for w in workspaces)
    running_sessions = sum(1 for s in sessions if s.get("status") == "running")
    return {
        "stats": {
            "workspaces": len(workspaces),
            "total_tokens": total_tokens,
            "models_enabled": sum(1 for m in models if m["enabled"]),
            "models_total": len(models),
            "sessions_total": len(sessions),
            "sessions_running": running_sessions,
        },
        "workspaces": workspaces,
        "users": auth.list_users(),
        "models": models,
        "sessions": sessions[:30],
        "system_prompt": cms.get_setting("system_prompt", ""),
        "default_system_prompt": ai_harness.AI_HARNESS_CONTEXT,
        "role_routes": orchestrator.get_role_routes(),
        "role_matrix": orchestrator.get_effective_matrix(),
    }


@app.post("/api/admin/workspaces", status_code=201)
def admin_create_workspace(body: dict):
    try:
        return cms.upsert_workspace(
            body.get("id") or "",
            name=body.get("name"),
            tier=body.get("tier") or "free",
            tokens_limit=body.get("tokens_limit"),
            reset_usage=bool(body.get("reset_usage", False)),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.put("/api/admin/workspaces/{ws_id}")
def admin_update_workspace(ws_id: str, body: dict):
    try:
        return cms.upsert_workspace(
            ws_id,
            name=body.get("name"),
            tier=body.get("tier"),
            tokens_limit=body.get("tokens_limit"),
            reset_usage=bool(body.get("reset_usage", False)),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/admin/workspaces/{ws_id}/rotate-key")
def admin_rotate_workspace_key(ws_id: str):
    try:
        return cms.upsert_workspace(ws_id, rotate_key=True)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/admin/users", status_code=201)
def admin_create_user(body: dict):
    try:
        return auth.create_user(
            body.get("email") or "",
            body.get("password") or "",
            role=(body.get("role") or "user").strip().lower(),
            workspace_id=body.get("workspace_id") or "default",
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int):
    if not auth.delete_user(user_id):
        raise HTTPException(404, "User not found")
    return {"ok": True}


@app.get("/api/admin/db")
def admin_db_inspect(table: Optional[str] = None, limit: int = 200):
    conn = get_connection()
    try:
        tbls = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        counts = {
            t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            for t in tbls
        }
        selected = table or ("users" if "users" in tbls else (tbls[0] if tbls else None))
        if selected and selected not in tbls:
            raise HTTPException(400, f"Unknown table: {selected}")
        cols, rows = [], []
        if selected:
            cur = conn.execute(f'SELECT * FROM "{selected}" LIMIT ?', (max(1, min(limit, 500)),))
            cols = [d[0] for d in cur.description]
            for r in cur.fetchall():
                row_out = []
                for col_name, val in zip(cols, r):
                    if col_name == "password_hash" and isinstance(val, str):
                        row_out.append(val[:22] + "…")
                    elif col_name == "token" and isinstance(val, str):
                        row_out.append(val[:12] + "…")
                    else:
                        row_out.append(val)
                rows.append(row_out)
        return {
            "tables": [{"name": t, "count": counts[t]} for t in tbls],
            "selected": selected,
            "columns": cols,
            "rows": rows,
        }
    finally:
        conn.close()


@app.put("/api/admin/models/{model_id}")
def admin_update_model(model_id: str, body: dict):
    try:
        m = cms.update_model(
            model_id,
            label=body.get("label"),
            description=body.get("description"),
            required_tier=body.get("required_tier"),
            enabled=body.get("enabled"),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not m:
        raise HTTPException(404, "Model not found")
    return m


@app.put("/api/admin/settings")
def admin_update_settings(body: dict):
    out = {}
    if "system_prompt" in body:
        saved = cms.set_setting("system_prompt", body.get("system_prompt"))
        out["system_prompt"] = saved
        out["effective_prompt"] = cms.get_system_prompt(ai_harness.AI_HARNESS_CONTEXT)
    if "role_routes" in body and isinstance(body["role_routes"], dict):
        out["role_routes"] = orchestrator.set_role_routes(body["role_routes"])
    return out or {"system_prompt": cms.get_setting("system_prompt", ""), "role_routes": orchestrator.get_role_routes()}


@app.post("/api/ai/route-preview")
def preview_ai_route(body: dict):
    return orchestrator.build_route_plan(body.get("prompt") or "", resolve_workspace())


@app.post("/api/ai/sessions", status_code=201)
def start_ai_session(req: AIRequest):
    if not req.prompt.strip() and not req.media:
        raise HTTPException(400, "Prompt is empty")
    _check_media(req.media)
    ws = resolve_workspace()
    prompt_to_run = req.prompt
    if req.model == "auto":
        plan = orchestrator.build_route_plan(req.prompt, ws)
        req_model = plan["primary_model"]
        if plan["mode"] == "orchestrated":
            slice_txt = "\n".join(f"  - [{s['role']}] {s['task']}" for s in plan["slices"])
            prompt_to_run = f"{req.prompt}\n\n[Orchestrator Slice Plan:\n{slice_txt}]"
    else:
        req_model = req.model if req.model in ai_harness.AI_MODELS else None
    req_effort = req.effort if req.effort in ai_harness.AI_EFFORTS else None
    allowed, status_code, detail = subscription.check_tier_access(ws, req_model, req_effort)
    if not allowed:
        raise HTTPException(status_code, detail)
    if ai_harness.any_running(AI_DIR):
        raise HTTPException(409, "Another AI session is currently running")
    sid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    sdir = AI_DIR / sid
    sdir.mkdir()
    (sdir / "meta.json").write_text(json.dumps({
        "id": sid, "prompt": req.prompt or "(attachment)", "messages": 0,
        "workspace_id": ws,
        "started": time.time(), "status": "running",
    }, indent=2))
    ai_live[sid] = {"lines": [], "done": False}
    threading.Thread(
        target=ai_harness.run_session,
        args=(
            sid, prompt_to_run, sdir, None, req.media,
            req_model, req_effort,
            ROOT, MEDIA, ws, ai_live, req.run_id, RUNS,
        ),
        daemon=True,
    ).start()
    return {"id": sid}


@app.post("/api/ai/sessions/{sid}/messages", status_code=201)
def continue_ai_session(sid: str, req: AIRequest):
    if not req.prompt.strip() and not req.media:
        raise HTTPException(400, "Prompt is empty")
    _check_media(req.media)
    sdir = AI_DIR / sid
    if not sdir.exists():
        raise HTTPException(404, "Session not found")
    meta = _load_meta(sdir) or {}
    # anti-IDOR: sesi milik workspace lain dianggap tidak ada
    ws = resolve_workspace()
    if meta.get("workspace_id", "default") != ws:
        raise HTTPException(404, "Session not found")
    if meta.get("status") == "running":
        raise HTTPException(409, "Session is already running")
    if ai_harness.any_running(AI_DIR, except_sid=sid):
        raise HTTPException(409, "Another AI session is currently running")
    if req.model == "auto":
        plan = orchestrator.build_route_plan(req.prompt, ws)
        req_model = plan["primary_model"]
    else:
        req_model = req.model if req.model in ai_harness.AI_MODELS else None
    req_effort = req.effort if req.effort in ai_harness.AI_EFFORTS else None
    allowed, status_code, detail = subscription.check_tier_access(ws, req_model, req_effort)
    if not allowed:
        raise HTTPException(status_code, detail)
    meta["status"] = "running"
    (sdir / "meta.json").write_text(json.dumps(meta, indent=2))
    ai_live[sid] = {"lines": [], "done": False}
    threading.Thread(
        target=ai_harness.run_session,
        args=(
            sid, req.prompt, sdir, ai_harness.session_conversation_id(sdir, meta),
            req.media,
            req_model, req_effort,
            ROOT, MEDIA, ws, ai_live, req.run_id, RUNS,
        ),
        daemon=True,
    ).start()
    return {"id": sid}


@app.post("/api/ai/sessions/{sid}/stop")
def stop_ai_session(sid: str, graceful: bool = False):
    sdir = AI_DIR / sid
    if not sdir.exists():
        raise HTTPException(404, "Sesi tidak ditemukan")
    meta = _load_meta(sdir) or {}
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Sesi tidak ditemukan")
    stopped = ai_harness.stop_session(sid, AI_DIR, ai_live, graceful)
    return {"ok": True, "stopped": stopped}


@app.post("/api/ai/sessions/{sid}/handoff")
def handoff_ai_session(sid: str):
    sdir = AI_DIR / sid
    if not sdir.exists():
        raise HTTPException(404, "Sesi tidak ditemukan")
    meta = _load_meta(sdir) or {}
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Sesi tidak ditemukan")
    return {"id": sid, "handoff": ai_harness.build_session_handoff(sdir)}


@app.delete("/api/ai/sessions/{sid}")
def delete_ai_session(sid: str):
    sdir = AI_DIR / sid
    if not sdir.exists():
        raise HTTPException(404, "Sesi tidak ditemukan")
    meta = _load_meta(sdir) or {}
    # anti-IDOR: sesi milik workspace lain dianggap tidak ada
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Sesi tidak ditemukan")
    if meta.get("status") == "running":
        raise HTTPException(409, "Sesi masih berjalan")
    shutil.rmtree(sdir)
    ai_live.pop(sid, None)
    return {"ok": True}


@app.get("/api/ai/sessions")
def list_ai_sessions():
    sessions = []
    ws = resolve_workspace()
    for d in sorted(AI_DIR.iterdir(), reverse=True):
        if d.is_dir():
            m = _load_meta(d)
            if m and m.get("workspace_id", "default") == ws:
                sessions.append(m)
    return {"sessions": sessions}


@app.get("/api/ai/sessions/{sid}")
def ai_session_detail(sid: str):
    sdir = AI_DIR / sid
    if not sdir.exists():
        raise HTTPException(404, "Sesi tidak ditemukan")
    meta = _load_meta(sdir) or {}
    # anti-IDOR: sesi milik workspace lain dianggap tidak ada
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Sesi tidak ditemukan")
    events = []
    if (sdir / "events.jsonl").exists():
        for line in (sdir / "events.jsonl").read_text().splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    elif sid in ai_live:
        events = list(ai_live[sid]["lines"])
    return {"meta": meta, "events": events}


@app.get("/api/ai/sessions/{sid}/stream")
def stream_ai_session(sid: str):
    def gen():
        buf = ai_live.get(sid)
        if buf is None:
            yield "event: done\ndata: {}\n\n"
            return
        sent = 0
        while True:
            while sent < len(buf["lines"]):
                yield f"data: {json.dumps(buf['lines'][sent], ensure_ascii=False)}\n\n"
                sent += 1
            if buf["done"]:
                yield "event: done\ndata: {}\n\n"
                return
            time.sleep(0.3)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


# ---------- Capabilities ----------
@app.get("/api/capabilities")
def get_capabilities():
    return json.loads(CAPS_FILE.read_text())


@app.put("/api/capabilities")
def put_capabilities(body: dict = Body(...)):
    CAPS_FILE.write_text(json.dumps(body, indent=2) + "\n")
    return {"ok": True}


# ---------- Scenarios (dari DB) ----------
@app.get("/api/scenarios")
def list_scenarios(module: Optional[str] = None, status: Optional[str] = None,
                   only_ever_passed: bool = False):
    """Field ever_passed selalu dihitung (scan dashboard/runs/*/result.xml
    per-testcase — murah, ±34 run). only_ever_passed=True: hanya TC yang sudah
    jadi (punya pytest_path) DAN pernah PASSED yang dikembalikan."""
    passed_files = _passed_tc_paths()
    last_runs = _last_run_by_file()
    ws = resolve_workspace()
    db = get_connection()
    query = ("SELECT code, title, module, description, priority, status, "
             "created_at, updated_at FROM test_cases WHERE workspace_id = ?")
    params = [ws]
    if module:
        query += " AND module = ?"; params.append(module)
    if status:
        query += " AND status = ?"; params.append(status)
    query += " ORDER BY code"
    rows = db.execute(query, params).fetchall()
    cols = ["code", "title", "module", "description", "priority", "status", "created_at", "updated_at"]
    # step + test data per TC diambil sekali (bulk) supaya tabel bisa langsung menampilkannya
    steps_by_code, vars_by_code = {}, {}
    for code_, seq, action, tdata, expected in db.execute(
            "SELECT tc.code, s.seq, s.action, s.test_data, s.expected FROM test_steps s "
            "JOIN test_cases tc ON tc.id = s.tc_id WHERE s.workspace_id = ? "
            "ORDER BY tc.code, s.seq", (ws,)).fetchall():
        steps_by_code.setdefault(code_, []).append(
            {"seq": seq, "action": action, "test_data": tdata, "expected": expected})
    for code_, key, value in db.execute(
            "SELECT tc.code, v.key, v.value FROM test_vars v "
            "JOIN test_cases tc ON tc.id = v.tc_id WHERE v.workspace_id = ? "
            "ORDER BY tc.code, v.key", (ws,)).fetchall():
        vars_by_code.setdefault(code_, {})[key] = value
    scenarios = []
    for r in rows:
        s = dict(zip(cols, r))
        s["title"] = re.sub(r"^\[PREPAID XL GO - EN SUBS\]\s*-\s*", "", s.get("title") or "")
        s["title"] = re.sub(r"\s*\(MYXL-PRE-\d+\.{2,}\d+\)$", "", s["title"] or "")
        row = db.execute(
            "SELECT value FROM test_data WHERE tc_id = "
            "(SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?) "
            "AND key = 'pytest_path' AND workspace_id = ?",
            (s["code"], ws, ws)
        ).fetchone()
        def _jval(raw):
            try:
                return json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                return raw or ""
        s["pytest_path"] = _jval(row[0]) if row else ""
        ios_row = db.execute(
            "SELECT value FROM test_data WHERE tc_id = "
            "(SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?) "
            "AND key = 'ios_pytest_path' AND workspace_id = ?",
            (s["code"], ws, ws)
        ).fetchone()
        ios_path = _jval(ios_row[0]) if ios_row else ""
        if not ios_path and s["pytest_path"]:
            base_file = s["pytest_path"].split("::", 1)[0]
            fname = Path(base_file).name
            if fname.startswith("test_") and not fname.startswith("test_ios_"):
                candidate = Path("tests") / ("test_ios_" + fname[len("test_"):])
                if (ROOT / candidate).exists():
                    ios_path = str(candidate)
        s["ios_pytest_path"] = ios_path
        test_file = s["pytest_path"].split("::", 1)[0] if s["pytest_path"] else ""
        # pernah passed? bandingkan file test dari pytest_path dengan riwayat run
        s["ever_passed"] = bool(test_file) and test_file in passed_files
        # last run (dashboard saja — run via CLI tidak tercatat)
        s["last_run"] = last_runs.get(test_file, {}) if test_file else {}
        s["steps"] = steps_by_code.get(s["code"], [])
        s["vars"] = vars_by_code.get(s["code"], {})
        if only_ever_passed and not s["ever_passed"]:
            continue
        scenarios.append(s)
    db.close()
    return {"scenarios": scenarios}


@app.get("/api/scenarios/modules")
def scenario_modules():
    db = get_connection()
    rows = db.execute("SELECT DISTINCT module FROM test_cases "
                      "WHERE workspace_id = ? ORDER BY module",
                      (resolve_workspace(),)).fetchall()
    db.close()
    return {"modules": [r[0] for r in rows]}


@app.get("/api/scenarios/{code}")
def scenario_detail(code: str):
    db = get_connection()
    ws = resolve_workspace()
    tc = db.execute(
        "SELECT code, title, module, description, priority, status, created_at "
        "FROM test_cases WHERE code = ? AND workspace_id = ?",
        (code, ws)).fetchone()
    if not tc:
        raise HTTPException(404, "Scenario tidak ditemukan")
    cols = ["code", "title", "module", "description", "priority", "status", "created_at"]
    s = dict(zip(cols, tc))
    s["title"] = re.sub(r"^\[PREPAID XL GO - EN SUBS\]\s*-\s*", "", s.get("title") or "")
    tdata = db.execute(
        "SELECT key, value, env FROM test_data WHERE tc_id = "
        "(SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?) "
        "AND workspace_id = ? ORDER BY key",
        (code, ws, ws)).fetchall()
    steps = db.execute(
        "SELECT seq, action, test_data, expected FROM test_steps "
        "WHERE tc_id = (SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?) "
        "AND workspace_id = ? ORDER BY seq",
        (code, ws, ws)).fetchall()
    vars_ = db.execute(
        "SELECT key, value FROM test_vars "
        "WHERE tc_id = (SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?) "
        "AND workspace_id = ? ORDER BY key",
        (code, ws, ws)).fetchall()
    db.close()
    return {
        "scenario": s,
        "data": [{"key": r[0], "value": r[1], "env": r[2]} for r in tdata],
        "vars": [{"key": r[0], "value": r[1]} for r in vars_],
        "steps": [{"seq": r[0], "action": r[1], "test_data": r[2], "expected": r[3]}
                  for r in steps],
    }


@app.put("/api/scenarios/{code}")
def update_scenario(code: str, body: dict = Body(...)):
    """Simpan edit test data (vars) & step dari panel dashboard.

    Body: {"vars": {key: value}, "steps": [{action, test_data, expected}]}
    Bagian yang tidak dikirim tidak diubah. Hanya DB (bukan seed JSON).
    """
    db = get_connection()
    row = db.execute("SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?",
                     (code, resolve_workspace())).fetchone()
    if not row:
        db.close()
        raise HTTPException(404, "Scenario tidak ditemukan")
    tc_id = row[0]
    if isinstance(body.get("vars"), dict):
        db.execute("DELETE FROM test_vars WHERE tc_id = ?", (tc_id,))
        for k, v in body["vars"].items():
            db.execute("INSERT INTO test_vars (tc_id, key, value) VALUES (?, ?, ?)",
                       (tc_id, str(k), "" if v is None else str(v)))
    if isinstance(body.get("steps"), list):
        db.execute("DELETE FROM test_steps WHERE tc_id = ?", (tc_id,))
        for seq, st in enumerate(body["steps"], 1):
            db.execute(
                "INSERT INTO test_steps (tc_id, seq, action, test_data, expected) "
                "VALUES (?, ?, ?, ?, ?)",
                (tc_id, seq, st.get("action", ""), st.get("test_data", ""),
                 st.get("expected", "")),
            )
    db.execute("UPDATE test_cases SET updated_at = ? WHERE id = ?",
               (time.strftime("%Y-%m-%dT%H:%M:%S"), tc_id))
    db.commit()
    db.close()
    return {"ok": True}


def _compress_png_for_email(path: Path) -> tuple[bytes, str]:
    """Kompres PNG untuk email ke 540px WebP q=85 (jauh lebih kecil dari video, teks tetap rapi)."""
    orig = path.read_bytes()
    try:
        import io
        from PIL import Image

        with Image.open(path) as im:
            w, h = im.size
            target = im.resize((540, int(h * 540 / w)), Image.Resampling.LANCZOS) if w > 540 else im
            buf = io.BytesIO()
            target.save(buf, format="WEBP", quality=75, method=6)
            out = buf.getvalue()
            if 0 < len(out) < len(orig):
                return out, "image/webp"
    except Exception:
        pass
    return orig, "image/png"


def _compress_video_for_email(path: Path) -> bytes:
    """Kompres MP4 2x speed untuk email: landscape (Web) 720px CRF 28, portrait (HP) 480px CRF 31."""
    orig = path.read_bytes()
    ffmpeg = shutil.which("ffmpeg") or (
        "/usr/bin/ffmpeg" if Path("/usr/bin/ffmpeg").is_file() else None
    )
    if not ffmpeg:
        return orig
    import tempfile

    ffprobe = shutil.which("ffprobe") or (
        "/usr/bin/ffprobe" if Path("/usr/bin/ffprobe").is_file() else None
    )
    is_landscape = False
    if ffprobe:
        try:
            dims = subprocess.check_output(
                [ffprobe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
                text=True, timeout=10,
            ).strip()
            if "x" in dims:
                w, h = (int(x) for x in dims.split("x", 1))
                is_landscape = w > h
        except Exception:
            pass

    vf = "setpts=0.5*PTS,scale=720:-2,fps=15" if is_landscape else "setpts=0.5*PTS,scale=480:-2,fps=12"
    crf = "28" if is_landscape else "31"

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
            tmp_path = Path(tf.name)
        res = subprocess.run(
            [
                ffmpeg, "-y", "-i", str(path),
                "-map", "0:v:0", "-vf", vf,
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-preset", "veryfast", "-crf", crf,
                "-movflags", "+faststart", str(tmp_path),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90,
        )
        if res.returncode == 0 and tmp_path.is_file():
            out = tmp_path.read_bytes()
            if 1024 < len(out) < len(orig):
                return out
    except Exception:
        pass
    finally:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)
    return orig


@app.get("/api/runs/{run_id}/report")
def get_run_report(run_id: str):
    """Render halaman HTML report ringkas (Fase 3) untuk preview di localhost."""
    run_dir = RUNS / run_id
    if not run_dir.is_dir():
        raise HTTPException(404, "Run tidak ditemukan")
    from dashboard.report_template import build_run_report_html

    return HTMLResponse(build_run_report_html(run_dir))


@app.post("/api/runs/{run_id}/ack")
def send_run_ack(run_id: str, body: dict = Body(...)):
    """Antrekan pengiriman email ACK (kompresi + SMTP di background) agar UI langsung merespons."""
    import base64
    import html as _html
    import smtplib
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email import encoders

    run_dir = RUNS / run_id
    if not run_dir.exists():
        raise HTTPException(404, "Run tidak ditemukan")

    subject = body.get("subject") or f"Execution Report - {run_id}"
    html_body = body.get("html_body") or ""
    standalone_html = body.get("standalone_html") or ""
    recipients = body.get("recipients") or ["qa-digitalplatform@xlsmart.co.id"]
    if isinstance(recipients, str):
        recipients = [recipients]

    def _deliver():
        nonlocal standalone_html
        try:
            ev_dir = run_dir / "evidence"
            if standalone_html and ev_dir.exists():
                for f in ev_dir.iterdir():
                    if not f.is_file():
                        continue
                    ext = f.suffix.lower()
                    orig_name = f.name
                    ref = f"/api/runs/{run_id}/evidence/{orig_name}"
                    if ref not in standalone_html:
                        continue
                    mime = "video/mp4" if ext == ".mp4" else "image/png" if ext == ".png" else "image/jpeg" if ext in (".jpg", ".jpeg") else None
                    if not mime:
                        continue
                    if ext == ".png":
                        raw, mime = _compress_png_for_email(f)
                    elif ext == ".mp4":
                        raw = _compress_video_for_email(f)
                    else:
                        raw = f.read_bytes()
                    b64 = base64.b64encode(raw).decode("ascii")
                    data_uri = f"data:{mime};base64,{b64}"
                    standalone_html = standalone_html.replace(f'href="{ref}"', 'href="#"').replace(ref, data_uri)
                # Lightbox (sekali, di luar loop) agar gambar bisa diklik di standalone HTML
                lb_path = DASH / "static" / "lightbox.html"
                if lb_path.is_file():
                    standalone_html = standalone_html.replace("</body>", lb_path.read_text() + "</body>")
            if standalone_html:
                static_dir = DASH / "static"
                for name in ("logo-mark.png", "logo.png", "favicon.png"):
                    p = static_dir / name
                    if p.is_file():
                        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                        standalone_html = standalone_html.replace(f"/static/{name}", f"data:image/png;base64,{b64}")
            else:
                standalone_html = (
                    "<!doctype html><html><head><meta charset='utf-8'>"
                    f"<title>{_html.escape(subject)}</title></head><body>{html_body}</body></html>"
                )

            sender = "dtautomation@xlsmart.co.id"
            msg = MIMEMultipart("mixed")
            msg["Subject"] = subject
            msg["From"] = sender
            msg["To"] = ", ".join(recipients)
            msg.attach(MIMEText(html_body, "html", "utf-8"))

            att = MIMEBase("text", "html")
            att.set_payload(standalone_html.encode("utf-8"))
            encoders.encode_base64(att)
            att.add_header("Content-Disposition", "attachment", filename="report-standalone.html")
            msg.attach(att)

            with smtplib.SMTP_SSL("sg-smtp.qcloudmail.com", 465, timeout=30) as srv:
                srv.login(sender, "C57Vfyk3zYY2Vnlbeh8B")
                srv.sendmail(sender, recipients, msg.as_string())
            print(f"[ack] sent run={run_id} size={len(standalone_html)//1024}KB -> {recipients}", flush=True)
        except Exception as exc:
            print(f"[ack] gagal run={run_id}: {exc}", flush=True)

    threading.Thread(target=_deliver, daemon=True).start()
    return {"ok": True, "queued": True, "recipients": recipients}
