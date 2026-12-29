#!/usr/bin/env python3
"""mahyrAI Dashboard — server FastAPI untuk run test, lihat history, kelola config.

Jalankan dari root mahyrAI (dengan venv aktif):
    uvicorn dashboard.app:app --host 0.0.0.0 --port 8000
(--host 0.0.0.0 agar bisa dibuka dari iPhone satu Wi-Fi via http://<ip Mac>:8000)
"""
import hashlib
import hmac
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

import anyio
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.gzip import GZipMiddleware
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent  # mahyrAI/
sys.path.insert(0, str(ROOT))
from db import (  # noqa: E402
    add_qa_note, approve_test_case, delete_qa_note, delete_workspace_var,
    get_connection, get_workspace_smtp, list_qa_notes, list_workspace_vars,
    register_test_case, reject_test_case, reset_request_workspace,
    resolve_workspace, set_request_workspace, set_workspace_smtp,
    set_workspace_var, update_qa_note_status, vars_for_run,
)
import secrets_crypto  # noqa: E402
from config.environments import get_ai_dir, get_data_dir, get_env_profile, get_runs_dir, resolve_env  # noqa: E402
from dashboard import ai_harness, auth, bridge, ci_client, cms, openrouter_runner, orchestrator, subscription  # noqa: E402
DASH = Path(__file__).resolve().parent
RUNS = get_runs_dir()
RUNS.mkdir(parents=True, exist_ok=True)
AI_DIR = get_ai_dir()
AI_DIR.mkdir(parents=True, exist_ok=True)
CAPS_FILE = ROOT / "config" / "capabilities.json"
KNOWN_DEVICES_FILE = get_data_dir() / "known_devices.json"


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

_GZIP_SKIP_EXTS = (
    ".mp4", ".webm", ".mov", ".mkv", ".png", ".jpg", ".jpeg",
    ".gif", ".webp", ".pdf", ".zip", ".gz",
)


class _SafeGZipMiddleware:
    """Toggleable GZip middleware that bypasses SSE streams and pre-compressed media."""

    def __init__(self, app, minimum_size: int = 1024, compresslevel: int = 5):
        self.raw_app = app
        self.gzip_app = GZipMiddleware(
            app,
            minimum_size=minimum_size,
            compresslevel=compresslevel,
        )

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.raw_app(scope, receive, send)
            return
        if os.environ.get("MAHYRAI_GZIP", "1").strip().lower() in ("0", "false", "no", "off"):
            await self.raw_app(scope, receive, send)
            return
        path = str(scope.get("path") or "").lower()
        if path.endswith("/stream") or path.endswith(_GZIP_SKIP_EXTS) or path.startswith("/api/ai/media/"):
            await self.raw_app(scope, receive, send)
            return
        await self.gzip_app(scope, receive, send)


app = FastAPI(title="mahyrAI")
app.add_middleware(_SafeGZipMiddleware, minimum_size=1024, compresslevel=5)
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
    env_info = get_env_profile()
    return {
        "authenticated": bool(ws or sess),
        "user": sess,
        "workspace_id": ws or resolve_workspace(),
        "sandbox_workspaces": list(auth.SANDBOX_WORKSPACES.keys()) if (sess and sess.get("role") == "superadmin") else [],
        "auth_required": auth.auth_required(),
        "admin_protected": bool(auth.admin_key_value()),
        "admin_authorized": auth.is_admin_authorized(request),
        "env": env_info["env"],
        "env_label": env_info["label"],
    }


def _is_https(request: Optional[Request]) -> bool:
    """Detect HTTPS either directly or behind a TLS-terminating proxy (e.g. cloudflared)."""
    if request is None:
        return False
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto == "https":
        return True
    return request.url.scheme == "https"


@app.post("/api/auth/login")
def auth_login(body: dict, request: Request = None):
    email = (body.get("email") or "").strip()
    password = body.get("password") or ""
    ip = auth.client_ip_from_request(request)
    is_secure = _is_https(request)
    if email:
        bucket = f"user:{ip}:{email.lower()}"
        allowed, retry_after = auth.check_login_rate_limit(bucket)
        if not allowed:
            raise HTTPException(
                429,
                f"Too many failed login attempts. Try again in {retry_after}s",
                headers={"Retry-After": str(retry_after)},
            )
        local_part = email.split("@", 1)[0].lower()
        active_env = resolve_env()
        hdrs = request.headers if request is not None else {}
        host = (hdrs.get("x-forwarded-host") or hdrs.get("host") or "").lower()
        if local_part.endswith("-stg"):
            if active_env != "staging" or "trycloudflare.com" not in host:
                raise HTTPException(403, "Staging account (-stg) is only allowed on the trycloudflare staging URL")
        elif local_part.endswith("-dev") and active_env != "dev":
            raise HTTPException(403, "Dev account (-dev) is only allowed in the dev environment")
        user = auth.authenticate_user(email, password)
        if not user:
            auth.record_login_failure(bucket)
            raise HTTPException(401, "Invalid email or password")
        auth.clear_login_failures(bucket)
        token = auth.create_session(user)
        resp = JSONResponse({"ok": True, "workspace_id": user["workspace_id"], "role": user["role"], "email": user["email"]})
        resp.set_cookie(auth.session_cookie_name(), token, httponly=True, samesite="lax", secure=is_secure, path="/", max_age=auth.SESSION_TTL_SEC)
        return resp

    key = (body.get("access_key") or "").strip()
    key_bucket = f"wskey:{ip}"
    allowed, retry_after = auth.check_login_rate_limit(key_bucket)
    if not allowed:
        raise HTTPException(
            429,
            f"Too many failed login attempts. Try again in {retry_after}s",
            headers={"Retry-After": str(retry_after)},
        )
    ws = auth.lookup_workspace_by_key(key)
    if not ws:
        auth.record_login_failure(key_bucket)
        raise HTTPException(401, "Invalid credentials")
    auth.clear_login_failures(key_bucket)
    resp = JSONResponse({"ok": True, "workspace_id": ws, "role": "user"})
    resp.set_cookie(auth.ws_cookie_name(), key, httponly=True, samesite="lax", secure=is_secure, path="/")
    return resp


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.delete_session(request.cookies.get(auth.session_cookie_name()) or "")
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.session_cookie_name(), path="/")
    resp.delete_cookie(auth.ws_cookie_name(), path="/")
    resp.delete_cookie(auth.admin_cookie_name(), path="/")
    resp.delete_cookie(auth.sandbox_ws_cookie_name(), path="/")
    return resp


@app.post("/api/auth/sandbox-workspace")
def switch_sandbox_workspace(body: dict, request: Request):
    sess = auth.get_session_user(request)
    if not sess or sess.get("role") != "superadmin":
        raise HTTPException(403, "Superadmin access required")
    target = (body.get("workspace_id") or "").strip()
    if target not in auth.SANDBOX_WORKSPACES:
        raise HTTPException(400, "Only default and sandbox-<tier> workspaces are allowed")
    tier = auth.SANDBOX_WORKSPACES[target]
    if target != "default":
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        conn = get_connection()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO workspaces (id, name, created_at) VALUES (?, ?, ?)",
                (target, f"Sandbox ({tier.capitalize()})", now),
            )
            conn.commit()
        finally:
            conn.close()
        subscription.set_workspace_tier(target, tier)
    resp = JSONResponse({"ok": True, "workspace_id": target, "tier": tier})
    cname = auth.sandbox_ws_cookie_name()
    if target == "default":
        resp.delete_cookie(cname, path="/")
    else:
        resp.set_cookie(
            cname,
            target,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/",
            max_age=auth.SESSION_TTL_SEC,
        )
    return resp


@app.post("/api/admin/auth")
def admin_auth_login(body: dict, request: Request = None):
    ip = auth.client_ip_from_request(request)
    bucket = f"admin:{ip}"
    allowed, retry_after = auth.check_login_rate_limit(bucket)
    if not allowed:
        raise HTTPException(
            429,
            f"Too many failed admin login attempts. Try again in {retry_after}s",
            headers={"Retry-After": str(retry_after)},
        )
    expected = auth.admin_key_value()
    provided = (body.get("admin_key") or "").strip()
    if expected and provided != expected:
        auth.record_login_failure(bucket)
        raise HTTPException(401, "Invalid admin key")
    auth.clear_login_failures(bucket)
    resp = JSONResponse({"ok": True})
    if provided:
        resp.set_cookie(auth.admin_cookie_name(), provided, httponly=True, samesite="lax", secure=_is_https(request), path="/")
    return resp

live: dict[str, dict] = {}  # run_id -> {"lines": list[str], "done": bool}
ai_live: dict[str, dict] = {}  # session_id -> {"lines": list[dict], "done": bool}

# sesi AI berstatus "running" sisa proses server sebelumnya = yatim (proses
# agy-nya sudah mati) → tandai error supaya tidak memblokir sesi baru (409)
ai_harness.recover_orphaned_sessions(AI_DIR)
cms.purge_expired_runs(RUNS)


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


@app.get("/bank")
def scenario_bank(request: Request):
    if auth.auth_required() and not auth.workspace_from_request(request):
        return RedirectResponse("/login?next=/bank", status_code=302)
    return FileResponse(STATIC / "bank.html")


@app.get("/runner")
def runner_legacy(request: Request):
    if auth.auth_required() and not auth.workspace_from_request(request):
        return RedirectResponse("/login?next=/runner", status_code=302)
    return FileResponse(STATIC / "runner.html")


@app.get("/m/{module_name}")
def module_page(module_name: str, request: Request):
    if auth.auth_required() and not auth.workspace_from_request(request):
        return RedirectResponse(f"/login?next=/m/{module_name}", status_code=302)
    return FileResponse(STATIC / "module.html")


TASKBOARD_DIR = ROOT.parent / "mahyrai-taskboard"
JOURNEY_DIR = ROOT.parent / "mahyrai-journey"


@app.get("/tasks")
def taskboard_page(request: Request):
    if auth.auth_required() and not auth.workspace_from_request(request):
        return RedirectResponse("/login?next=/tasks", status_code=302)
    return FileResponse(TASKBOARD_DIR / "index.html")


@app.get("/journey")
def journey_page(request: Request):
    if auth.auth_required() and not auth.workspace_from_request(request):
        return RedirectResponse("/login?next=/journey", status_code=302)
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

    env_info = get_env_profile()
    return {
        "ok": True,
        "env": env_info["env"],
        "env_label": env_info["label"],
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
        try:
            proc = subprocess.run([_adb(), "devices", "-l"], capture_output=True, text=True)
            for line in proc.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) < 2:
                    continue
                serial, state = parts[0], parts[1]
                model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
                devices.append({"serial": serial, "model": model, "state": state, "platform": "android"})
        except FileNotFoundError:
            pass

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
    seen_serials = {d.get("serial") for d in devices}
    for bdev in bridge.hub.list_devices(resolve_workspace(), platform=plat):
        if bdev.get("serial") not in seen_serials:
            devices.append(bdev)
            seen_serials.add(bdev.get("serial"))
    known_map = _record_known_devices(devices)
    return {"devices": devices, "known": list(known_map.values())}


def _ensure_workspace_access_key(ws_id: str) -> str:
    conn = get_connection()
    try:
        row = conn.execute("SELECT access_key FROM workspaces WHERE id = ?", (ws_id,)).fetchone()
        if row and row[0]:
            return str(row[0])
        key = auth.generate_access_key()
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if row:
            conn.execute("UPDATE workspaces SET access_key = ? WHERE id = ?", (key, ws_id))
        else:
            conn.execute(
                "INSERT INTO workspaces (id, name, access_key, created_at) VALUES (?, ?, ?, ?)",
                (ws_id, ws_id, key, now),
            )
        conn.commit()
        return key
    finally:
        conn.close()


@app.get("/api/bridge/status")
def bridge_status(request: Request):
    ws = resolve_workspace()
    st = bridge.hub.status(ws)
    token = _ensure_workspace_access_key(ws)
    scheme = "https" if _is_https(request) else request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "127.0.0.1:8000"
    server_url = f"{scheme}://{host}".rstrip("/")
    return {
        **st,
        "client_download_path": "/api/bridge/client.py",
        "command": f'curl -sSL -H "X-Workspace-Key: {token}" {server_url}/api/bridge/client.py | python3 - --server {server_url} --token {token}',
        "manual_command": f"python3 mahyra_bridge.py --server {server_url} --token {token}",
    }


@app.get("/api/bridge/client.py")
def bridge_client_script():
    client_path = ROOT / "bridge" / "mahyra_bridge.py"
    if not client_path.is_file():
        raise HTTPException(404, "Bridge client script not found")
    return Response(
        content=client_path.read_text(encoding="utf-8"),
        media_type="text/x-python",
        headers={"Content-Disposition": 'attachment; filename="mahyra_bridge.py"'},
    )


@app.post("/api/bridge/heartbeat")
def bridge_heartbeat(body: dict = Body(default={})):
    ws = resolve_workspace()
    return bridge.hub.heartbeat(
        ws,
        body.get("devices") or [],
        appium_ok=bool(body.get("appium_ok", True)),
        host=str(body.get("host") or ""),
    )


@app.get("/api/bridge/poll")
async def bridge_poll(timeout: float = 20.0):
    ws = resolve_workspace()
    clamped = max(1.0, min(30.0, float(timeout)))
    req_item = await anyio.to_thread.run_sync(bridge.hub.poll_next, ws, clamped)
    if req_item is None:
        return Response(status_code=204)
    return JSONResponse(req_item)


@app.post("/api/bridge/respond/{req_id}")
def bridge_respond(req_id: str, body: dict = Body(default={})):
    ws = resolve_workspace()
    ok = bridge.hub.resolve_request(
        ws,
        req_id,
        int(body.get("status", 200)),
        body.get("headers") or {},
        str(body.get("body_b64") or ""),
    )
    if not ok:
        raise HTTPException(404, "Pending bridge request not found")
    return {"ok": True}


@app.post("/api/bridge/disconnect")
def bridge_disconnect():
    bridge.hub.disconnect(resolve_workspace())
    return {"ok": True}


@app.api_route(
    "/internal/bridge/{secret}/{ws_id}/{subpath:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
)
async def bridge_internal_proxy(secret: str, ws_id: str, subpath: str, request: Request):
    if not hmac.compare_digest(secret, bridge.INTERNAL_PROXY_SECRET):
        raise HTTPException(403, "Forbidden")
    hop = {"host", "content-length", "connection", "transfer-encoding", "keep-alive"}
    fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in hop}
    body = await request.body()
    path_with_query = f"/{subpath.lstrip('/')}"
    if request.url.query:
        path_with_query = f"{path_with_query}?{request.url.query}"
    status_code, resp_headers, resp_body = await anyio.to_thread.run_sync(
        bridge.hub.enqueue_and_wait,
        ws_id,
        request.method,
        path_with_query,
        fwd_headers,
        body,
    )
    safe_headers = {k: v for k, v in resp_headers.items() if k.lower() not in hop}
    return Response(content=resp_body, status_code=status_code, headers=safe_headers)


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


def _run_test_data(req: RunRequest, is_superadmin: bool = False) -> dict:
    """Test data (vars) untuk satu run.

    Prioritas: req.vars (nilai langsung dari UI) → vars TC di DB (req.code,
    fallback cocokkan pytest_path). Var berawalan '_' (mis. _precondition)
    bukan data test, jadi tidak ikut.
    """
    if req.vars:
        clean_vars = {
            str(k): "" if v is None else secrets_crypto.decrypt_var(str(v))
            for k, v in req.vars.items() if not str(k).startswith("_")
        }
        if not is_superadmin:
            db_vars = vars_for_run(req.code, req.tests)
            if clean_vars and clean_vars != db_vars:
                ok, detail = cms.check_workspace_entitlement(resolve_workspace(), "editable_test_vars")
                if not ok:
                    raise HTTPException(403, detail)
        return clean_vars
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
def _passed_tc_paths(ws: Optional[str] = None) -> set:
    """Path file pytest yang pernah berstatus PASSED untuk workspace aktif."""
    active_ws = ws or resolve_workspace()
    passed = set()
    if not RUNS.exists():
        return passed
    for d in RUNS.iterdir():
        if not d.is_dir():
            continue
        meta = _load_meta(d)
        if not meta or meta.get("workspace_id", "default") != active_ws:
            continue
        for nodeid, status in _per_test_results(d / "result.xml").items():
            if status == "PASSED":
                passed.add(nodeid.split("::", 1)[0])
    return passed


def _last_run_by_file(ws: Optional[str] = None) -> dict:
    """Run TERAKHIR per file pytest untuk workspace aktif: {path: {id, status, started, duration}}."""
    active_ws = ws or resolve_workspace()
    out = {}
    if not RUNS.exists():
        return out
    run_dirs = sorted((d for d in RUNS.iterdir() if d.is_dir()), reverse=True)
    for d in run_dirs:
        meta = _load_meta(d)
        if not meta or meta.get("workspace_id", "default") != active_ws:
            continue
        results = _per_test_results(d / "result.xml")
        if not results:
            continue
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


def _run_thread(run_id: str, req: RunRequest, rdir: Path, data: dict, ws: str):
    buf = live[run_id]
    rp = cms.get_workspace_reporting_policy(ws)
    env = {**os.environ, "CAPS": req.caps, "PYTHONUNBUFFERED": "1",
           # conftest menaruh evidence (screenshot fail + screen recording)
           # ke folder run ini.
           "MAHYRAI_RUN_DIR": str(rdir),
           "MAHYRAI_EVIDENCE_LOG": "1" if rp.get("log", True) else "0",
           "MAHYRAI_EVIDENCE_SCREENSHOT": "1" if rp.get("screenshot", True) else "0",
           "MAHYRAI_EVIDENCE_VIDEO": "1" if rp.get("video", True) else "0"}
    if "::" not in ((req.tests or [""])[0]):
        env["MAHYRAI_ONE_VIDEO"] = "1"
    if req.udid:
        env["MAHYRAI_UDID"] = req.udid
    if bridge.hub.should_use_bridge(ws, req.udid):
        server_port = int(os.environ.get("MAHYRAI_PORT") or get_env_profile()["port"])
        env["APPIUM_URL"] = bridge.internal_appium_url(ws, server_port)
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
    with open(rdir / "output.log", "w") as logf:
        proc = subprocess.Popen(
            cmd, cwd=ROOT,
            env={**env, "WORKSPACE_ID": ws},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        for line in proc.stdout:
            clean_line = secrets_crypto.sanitize_paths(line, ROOT)
            buf["lines"].append(clean_line)
            logf.write(time.strftime("[%H:%M:%S] ") + clean_line)
            logf.flush()
        proc.wait()
    secrets_crypto.sanitize_file(rdir / "result.xml", ROOT)
    res = _parse_results(rdir / "result.xml")
    status = "error" if not res else ("failed" if res["failed"] or res["errors"] else "passed")
    meta = {
        "id": run_id, "caps": req.caps, "tests": req.tests, "code": req.code,
        "vars": secrets_crypto.mask_vars(data), "workspace_id": ws,
        "started": started, "duration": round(time.time() - started, 2),
        "status": status, **res,
    }
    (rdir / "meta.json").write_text(json.dumps(meta, indent=2))
    buf["done"] = True


def _load_meta(rdir: Path):
    try:
        meta = json.loads((rdir / "meta.json").read_text())
        if isinstance(meta, dict) and isinstance(meta.get("vars"), dict):
            meta["vars"] = secrets_crypto.mask_vars(meta["vars"])
        return meta
    except Exception:
        return None


@app.post("/api/runs", status_code=201)
def start_run(req: RunRequest, request: Request):
    RUNS.mkdir(parents=True, exist_ok=True)
    for d in RUNS.iterdir():
        m = _load_meta(d) if d.is_dir() else None
        # guard 409 hanya menilai run di workspace ini — run workspace lain
        # tidak memblokir workspace ini (anti-IDOR sekaligus)
        if m and m.get("status") == "running" \
                and m.get("workspace_id", "default") == resolve_workspace():
            raise HTTPException(409, "Masih ada run yang berjalan")
    ws = resolve_workspace()
    u = auth.get_session_user(request)
    is_superadmin = bool(u and u.get("role") == "superadmin")
    data = _run_test_data(req, is_superadmin=is_superadmin)
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    rdir = RUNS / run_id
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "meta.json").write_text(json.dumps({
        "id": run_id, "caps": req.caps, "tests": req.tests,
        "code": req.code, "vars": secrets_crypto.mask_vars(data),
        "workspace_id": ws,
        "started": time.time(), "status": "running",
    }, indent=2))
    live[run_id] = {"lines": [], "done": False}
    threading.Thread(target=_run_thread, args=(run_id, req, rdir, data, ws), daemon=True).start()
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
    if not RUNS.exists():
        return []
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
        log = secrets_crypto.sanitize_paths((rdir / "output.log").read_text(errors="replace"), ROOT)
    elif run_id in live:
        log = secrets_crypto.sanitize_paths("".join(live[run_id]["lines"]), ROOT)
    else:
        log = ""
    return {"meta": meta, "log": log}


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: str):
    """Hapus satu run beserta seluruh evidence-nya (anti-IDOR per workspace)."""
    rdir = RUNS / run_id
    if not rdir.is_dir():
        raise HTTPException(404, "Run tidak ditemukan")
    meta = _load_meta(rdir) or {}
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Run tidak ditemukan")
    if run_id in live and not live[run_id].get("done"):
        raise HTTPException(409, "Run masih berjalan, tunggu selesai sebelum menghapus")
    shutil.rmtree(rdir)
    live.pop(run_id, None)
    return {"ok": True, "deleted": run_id}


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
    ws = resolve_workspace()
    ok_mail, detail_mail = cms.check_workspace_entitlement(ws, "email_report")
    if not ok_mail:
        raise HTTPException(403, detail_mail)
    rp = cms.get_workspace_reporting_policy(ws)
    files = []
    if evdir.is_dir():
        for p in evdir.iterdir():
            kind = EVIDENCE_KINDS.get(p.suffix.lower())
            if not p.is_file() or not kind:
                continue
            if kind == "video" and not rp.get("video", True):
                continue
            if kind == "image" and not rp.get("screenshot", True):
                continue
            files.append({
                "name": p.name,
                "kind": kind,
                "size": p.stat().st_size,
                "mtime": p.stat().st_mtime,
                "url": f"/api/runs/{run_id}/evidence/{p.name}",
            })
    files.sort(key=lambda f: (f["kind"] != "video", f["name"]))
    return {"files": files, "policy": rp}


@app.api_route("/api/runs/{run_id}/evidence/{file_name}", methods=["GET", "HEAD"])
def get_evidence(run_id: str, file_name: str):
    evdir = _evidence_dir(run_id)
    if Path(file_name).name != file_name:
        raise HTTPException(404, "File tidak ditemukan")
    kind = EVIDENCE_KINDS.get(Path(file_name).suffix.lower())
    ws = resolve_workspace()
    ok_mail, detail_mail = cms.check_workspace_entitlement(ws, "email_report")
    if not ok_mail:
        raise HTTPException(403, detail_mail)
    rp = cms.get_workspace_reporting_policy(ws)
    if kind == "video" and not rp.get("video", True):
        raise HTTPException(403, "Video evidence is disabled for this subscription tier")
    if kind == "image" and not rp.get("screenshot", True):
        raise HTTPException(403, "Screenshot evidence is disabled for this subscription tier")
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
MEDIA.mkdir(parents=True, exist_ok=True)


class AIRequest(BaseModel):
    prompt: str
    media: list[str] = []  # nama file di MEDIA (hasil upload)
    model: Optional[str] = None
    effort: Optional[str] = None
    run_id: Optional[str] = None  # "latest" | "latest_failed" | <run_id>
    approval_mode: str = "auto"  # "auto" | "ask"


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
    ok, detail = cms.check_workspace_entitlement(resolve_workspace(), "media_upload")
    if not ok:
        raise HTTPException(403, detail)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ai_harness.MEDIA_EXTS:
        raise HTTPException(400, f"Tipe file tidak didukung: {ext or '(tanpa ekstensi)'}")
    data = await file.read()
    if len(data) > ai_harness.MEDIA_MAX:
        max_mb = ai_harness.MEDIA_MAX // (1024 * 1024)
        raise HTTPException(400, f"File terlalu besar (maks {max_mb} MB)")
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
    ws = resolve_workspace()
    sub = subscription.get_subscription(ws)
    # Hide internal provider_model_id mappings from regular workspace users.
    sub["models"] = [
        {k: v for k, v in m.items() if k != "provider_model_id"}
        for m in (sub.get("models") or [])
    ]
    sub["reporting_policy"] = cms.get_workspace_reporting_policy(ws)
    sub["entitlements"] = cms.get_workspace_entitlements(ws)
    return sub


@app.put("/api/subscription")
def update_subscription_tier(body: dict):
    tier = (body.get("tier") or "").strip().lower()
    reset_usage = bool(body.get("reset_usage", False))
    try:
        return subscription.set_workspace_tier(resolve_workspace(), tier, reset_usage=reset_usage)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


# ---------- Super-User CMS (/admin + /api/admin/*) ----------
def _admin_chart_data(days: int = 14) -> dict:
    """Aggregate global run & AI-session metrics (last N days, WIB) for CMS dashboard charts."""
    import datetime as _dt

    tz = _dt.timezone(_dt.timedelta(hours=7))
    today = _dt.datetime.now(tz).date()
    keys = [(today - _dt.timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    runs_daily = {k: {"date": k, "passed": 0, "failed": 0} for k in keys}
    sess_daily = {k: {"date": k, "sessions": 0, "tokens": 0} for k in keys}
    runs_by_ws: dict[str, dict] = {}
    sess_status: dict[str, int] = {}

    def _day(ts):
        try:
            return _dt.datetime.fromtimestamp(float(ts), tz).date().isoformat()
        except (TypeError, ValueError, OSError):
            return None

    if RUNS.is_dir():
        for d in RUNS.iterdir():
            if not d.is_dir():
                continue
            m = _load_meta(d) or {}
            status = str(m.get("status") or "").lower()
            if not status or status == "running":
                continue
            ok = status == "passed"
            ws = m.get("workspace_id", "default")
            agg = runs_by_ws.setdefault(ws, {"workspace_id": ws, "passed": 0, "failed": 0})
            agg["passed" if ok else "failed"] += 1
            k = _day(m.get("started"))
            if k in runs_daily:
                runs_daily[k]["passed" if ok else "failed"] += 1

    if AI_DIR.is_dir():
        for d in AI_DIR.iterdir():
            if not d.is_dir():
                continue
            m = _load_meta(d)
            if not m:
                continue
            st = str(m.get("status") or "unknown")
            sess_status[st] = sess_status.get(st, 0) + 1
            k = _day(m.get("started"))
            if k in sess_daily:
                sess_daily[k]["sessions"] += 1
                sess_daily[k]["tokens"] += int(m.get("total_tokens") or 0)

    return {
        "days": days,
        "runs_daily": list(runs_daily.values()),
        "sessions_daily": list(sess_daily.values()),
        "runs_by_workspace": sorted(runs_by_ws.values(), key=lambda r: -(r["passed"] + r["failed"])),
        "sessions_status": sess_status,
    }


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
        "reporting_policy": cms.get_reporting_policy(),
        "reporting_policy_base": cms.DEFAULT_REPORTING_POLICY,
        "tier_entitlements": cms.get_tier_entitlements(),
        "tier_entitlements_base": cms.DEFAULT_TIER_ENTITLEMENTS,
        "charts": _admin_chart_data(),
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
    tier = (body.get("tier") or "").strip().lower()
    if tier and tier not in subscription.TIER_POLICIES:
        raise HTTPException(400, f"Unknown tier: {tier}")
    try:
        user = auth.create_user(
            body.get("email") or "",
            body.get("password") or "",
            role=(body.get("role") or "user").strip().lower(),
            workspace_id=body.get("workspace_id") or "default",
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    cms.upsert_workspace(user["workspace_id"], tier=tier or None)
    sub = subscription.get_subscription(user["workspace_id"])
    return {**user, "tier": sub["tier"]}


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


@app.put("/api/admin/models/{model_id:path}")
def admin_update_model(model_id: str, body: dict):
    try:
        m = cms.update_model(
            model_id,
            label=body.get("label"),
            description=body.get("description"),
            required_tier=body.get("required_tier"),
            enabled=body.get("enabled"),
            provider_model_id=body.get("provider_model_id"),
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
    if "reporting_policy" in body and isinstance(body["reporting_policy"], dict):
        out["reporting_policy"] = cms.set_reporting_policy(body["reporting_policy"])
    if "tier_entitlements" in body and isinstance(body["tier_entitlements"], dict):
        out["tier_entitlements"] = cms.set_tier_entitlements(body["tier_entitlements"])
    return out or {"system_prompt": cms.get_setting("system_prompt", ""), "role_routes": orchestrator.get_role_routes(), "reporting_policy": cms.get_reporting_policy(), "tier_entitlements": cms.get_tier_entitlements()}


@app.get("/api/admin/ci/runs")
def admin_ci_runs(limit: int = 10, refresh: bool = False):
    """Fetch recent GitHub Actions workflow runs for the Super-User CMS."""
    return ci_client.fetch_ci_runs(limit=limit, refresh=refresh)


@app.get("/api/admin/ci/jobs/{job_id}/logs")
def admin_ci_job_logs(job_id: int):
    """Fetch and parse pytest results & clean log tail for a GitHub Actions job."""
    return ci_client.fetch_job_logs(job_id)


@app.post("/api/admin/ci/dispatch")
def admin_ci_dispatch(body: dict = Body(default={})):
    """Trigger the configured GitHub Actions CI workflow manually."""
    ref = str((body or {}).get("ref") or "master").strip()
    try:
        return ci_client.dispatch_ci_workflow(ref=ref)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/admin/ci/deploy-staging")
def admin_ci_deploy_staging(body: dict = Body(default={})):
    """Trigger the manual Build & Deploy Staging workflow."""
    ref = str((body or {}).get("ref") or "master").strip()
    try:
        return ci_client.dispatch_staging_deploy(ref=ref)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(400, str(exc))
    except ci_client.PromotionGateError as exc:
        raise HTTPException(409, str(exc))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/admin/ci/deploy-production")
def admin_ci_deploy_production(body: dict = Body(default={})):
    """Trigger the manual Deploy Production workflow (Tailscale + SSH)."""
    ref = str((body or {}).get("ref") or "master").strip()
    try:
        return ci_client.dispatch_production_deploy(ref=ref)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(400, str(exc))
    except ci_client.PromotionGateError as exc:
        raise HTTPException(409, str(exc))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/ai/route-preview")
def preview_ai_route(body: dict):
    return orchestrator.build_route_plan(body.get("prompt") or "", resolve_workspace())


@app.post("/api/ai/sessions", status_code=201)
def start_ai_session(req: AIRequest):
    if not req.prompt.strip() and not req.media:
        raise HTTPException(400, "Prompt is empty")
    _check_media(req.media)
    ws = resolve_workspace()
    if req.run_id:
        ok_tr, detail_tr = cms.check_workspace_entitlement(ws, "troubleshoot_ai")
        if not ok_tr:
            raise HTTPException(403, detail_tr)
    prompt_to_run = req.prompt
    if req.model == "auto":
        plan = orchestrator.build_route_plan(req.prompt, ws)
        req_model = plan["primary_model"]
        ent = cms.get_workspace_entitlements(ws)
        if plan["mode"] == "orchestrated" and ent.get("smart_orchestrator", True):
            slice_txt = "\n".join(f"  - [{s['role']}] {s['task']}" for s in plan["slices"])
            prompt_to_run = f"{req.prompt}\n\n[Orchestrator Slice Plan:\n{slice_txt}]"
    else:
        if req.model in ai_harness.AI_MODELS or (ai_harness.resolve_provider() == "openrouter" and "/" in (req.model or "")):
            req_model = req.model
        else:
            req_model = None
    req_effort = req.effort if req.effort in ai_harness.AI_EFFORTS else None
    allowed, status_code, detail = subscription.check_tier_access(ws, req_model, req_effort)
    if not allowed:
        raise HTTPException(status_code, detail)
    if ai_harness.any_running(AI_DIR, workspace_id=ws):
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
        kwargs={"approval_mode": req.approval_mode if req.approval_mode in ("auto", "ask") else "auto"},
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
    if ai_harness.any_running(AI_DIR, except_sid=sid, workspace_id=ws):
        raise HTTPException(409, "Another AI session is currently running")
    if req.model == "auto":
        plan = orchestrator.build_route_plan(req.prompt, ws)
        req_model = plan["primary_model"]
    else:
        if req.model in ai_harness.AI_MODELS or (ai_harness.resolve_provider() == "openrouter" and "/" in (req.model or "")):
            req_model = req.model
        else:
            req_model = None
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
        kwargs={"approval_mode": req.approval_mode if req.approval_mode in ("auto", "ask") else "auto"},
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


@app.post("/api/ai/sessions/{sid}/approve")
def approve_ai_tool(sid: str, body: dict = Body(...)):
    """Resolve a pending interactive tool approval request inside active workspace."""
    sdir = AI_DIR / sid
    if not sdir.exists():
        raise HTTPException(404, "Session not found")
    meta = _load_meta(sdir) or {}
    if meta.get("workspace_id", "default") != resolve_workspace():
        raise HTTPException(404, "Session not found")
    approval_id = str(body.get("approval_id") or "").strip()
    decision = str(body.get("decision") or "").strip().lower()
    if not approval_id or decision not in ("allow", "allow_session", "reject"):
        raise HTTPException(400, "approval_id and decision ('allow'|'allow_session'|'reject') required")
    if not openrouter_runner.resolve_approval(ai_live.get(sid), approval_id, decision):
        raise HTTPException(409, "No matching pending approval")
    return {"ok": True, "approval_id": approval_id, "decision": decision}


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
def _pytest_target_exists(pytest_path: str, cache: Optional[dict[Path, str]] = None) -> bool:
    """Return True only if the target file (and ::test_func, if specified) exists."""
    raw = (pytest_path or "").strip()
    if not raw:
        return False
    parts = raw.split("::")
    fpath = ROOT / parts[0].strip()
    if not fpath.is_file():
        return False
    if len(parts) == 1:
        return True
    func_name = parts[-1].split("[", 1)[0].strip()
    if not func_name:
        return True
    if cache is not None and fpath in cache:
        text = cache[fpath]
    else:
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        if cache is not None:
            cache[fpath] = text
    return bool(re.search(rf"^\s*(?:async\s+)?def\s+{re.escape(func_name)}\s*\(", text, re.M))


@app.get("/api/scenarios")
def list_scenarios(module: Optional[str] = None, status: Optional[str] = None,
                   only_ever_passed: bool = False):
    """Field ever_passed selalu dihitung (scan dashboard/runs/*/result.xml
    per-testcase — murah, ±34 run). only_ever_passed=True: hanya TC yang sudah
    jadi (punya pytest_path) DAN pernah PASSED yang dikembalikan."""
    ws = resolve_workspace()
    passed_files = _passed_tc_paths(ws)
    last_runs = _last_run_by_file(ws)
    db = get_connection()
    query = ("SELECT code, title, module, description, priority, tags, status, "
             "created_at, updated_at FROM test_cases WHERE workspace_id = ?")
    params = [ws]
    if module:
        query += " AND module = ?"; params.append(module)
    if status:
        query += " AND status = ?"; params.append(status)
    query += " ORDER BY code"
    rows = db.execute(query, params).fetchall()
    cols = ["code", "title", "module", "description", "priority", "tags", "status", "created_at", "updated_at"]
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
        vars_by_code.setdefault(code_, {})[key] = secrets_crypto.decrypt_var(value)
    att_by_code = {}
    for code_, raw_att in db.execute(
            "SELECT tc.code, td.value FROM test_data td "
            "JOIN test_cases tc ON tc.id = td.tc_id "
            "WHERE td.key = 'attachments' AND td.workspace_id = ?", (ws,)).fetchall():
        try:
            parsed_att = json.loads(raw_att or "[]")
            if isinstance(parsed_att, list):
                att_by_code[code_] = [
                    a for a in parsed_att if isinstance(a, dict) and a.get("stored")
                ]
        except (TypeError, json.JSONDecodeError):
            pass
    scenarios = []
    file_cache: dict[Path, str] = {}
    for r in rows:
        s = dict(zip(cols, r))
        try:
            parsed_tags = json.loads(s.get("tags") or "[]")
            s["tags"] = [str(t) for t in parsed_tags] if isinstance(parsed_tags, list) else []
        except (TypeError, json.JSONDecodeError):
            s["tags"] = []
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
                candidate = (Path("tests") / ("test_ios_" + fname[len("test_"):])) if ws == "default" else (Path("tests") / ws / ("test_ios_" + fname[len("test_"):]))
                if (ROOT / candidate).exists():
                    ios_path = str(candidate)
        s["ios_pytest_path"] = ios_path
        test_file = s["pytest_path"].split("::", 1)[0] if s["pytest_path"] else ""
        s["script_exists"] = _pytest_target_exists(s["pytest_path"], file_cache)
        # pernah passed? bandingkan file test dari pytest_path dengan riwayat run
        s["ever_passed"] = bool(test_file) and test_file in passed_files
        # last run (dashboard saja — run via CLI tidak tercatat)
        s["last_run"] = last_runs.get(test_file, {}) if test_file else {}
        s["steps"] = steps_by_code.get(s["code"], [])
        s["vars"] = vars_by_code.get(s["code"], {})
        s["attachments"] = att_by_code.get(s["code"], [])
        if only_ever_passed and not s["ever_passed"]:
            continue
        scenarios.append(s)
    db.close()
    return {"scenarios": scenarios}


@app.post("/api/scenarios", status_code=201)
def create_scenario(body: dict = Body(...)):
    """Buat Draft/Active TC baru di workspace aktif dari tombol + Add TC."""
    ws = resolve_workspace()
    code = str(body.get("code") or "").strip()
    title = str(body.get("title") or "").strip()
    module = str(body.get("module") or "").strip()
    if not code or not title or not module:
        raise HTTPException(400, "code, title, dan module wajib diisi")
    status = str(body.get("status") or "draft").strip()
    if status not in ("draft", "active"):
        raise HTTPException(400, "status harus 'draft' atau 'active'")

    pytest_path = body.get("pytest_path")
    if pytest_path is not None:
        pp = str(pytest_path).strip()
        if pp:
            file_part = pp.split("::", 1)[0].strip()
            while file_part.startswith("./"):
                file_part = file_part[2:]
            if ".." in Path(file_part).parts:
                raise HTTPException(400, "pytest_path tidak boleh mengandung '..'")
            if ws != "default" and not file_part.startswith(f"tests/{ws}/"):
                raise HTTPException(400, f"pytest_path harus di bawah tests/{ws}/")
            if "-SUITE-" not in code.upper():
                pp_parts = pp.split("::")
                if len(pp_parts) < 2 or not re.match(r"^test_[A-Za-z0-9_]+$", pp_parts[-1].strip()):
                    raise HTTPException(
                        400,
                        f"pytest_path '{pp}' wajib menyertakan '::test_<func>' untuk single TC "
                        f"(contoh: '{file_part}::test_login_valid')",
                    )
            pytest_path = pp
        else:
            pytest_path = ""

    raw_vars = body.get("vars")
    clean_vars = None
    if raw_vars is not None:
        if not isinstance(raw_vars, dict):
            raise HTTPException(400, "vars harus berupa object")
        clean_vars = {}
        for k, v in raw_vars.items():
            ks = str(k).strip()
            if not ks or "_" in ks:
                raise HTTPException(400, f"Key test_vars '{ks}' tidak boleh kosong atau mengandung '_'")
            clean_vars[ks] = "" if v is None else str(v)

    raw_steps = body.get("steps")
    clean_steps = None
    if raw_steps is not None:
        if not isinstance(raw_steps, list):
            raise HTTPException(400, "steps harus berupa list")
        clean_steps = [
            {
                "action": str(st.get("action") or ""),
                "test_data": str(st.get("test_data") or ""),
                "expected": str(st.get("expected") or ""),
            }
            for st in raw_steps
            if isinstance(st, dict)
        ]

    raw_priority = str(body.get("priority") or "normal").strip().lower()
    if raw_priority not in ("critical", "high", "normal", "low"):
        raise HTTPException(400, "priority harus salah satu dari: critical, high, normal, low")

    raw_tags = body.get("tags")
    clean_tags = None
    if raw_tags is not None:
        if isinstance(raw_tags, str):
            raw_list = raw_tags.split(",")
        elif isinstance(raw_tags, list):
            raw_list = raw_tags
        else:
            raise HTTPException(400, "tags harus berupa list atau string dipisah koma")
        clean_tags = [str(t).strip().lower() for t in raw_list if str(t or "").strip()]

    raw_attachments = body.get("attachments")
    clean_attachments = None
    if raw_attachments is not None:
        if not isinstance(raw_attachments, list):
            raise HTTPException(400, "attachments harus berupa list")
        clean_attachments = []
        for a in raw_attachments:
            if not isinstance(a, dict):
                continue
            stored = Path(str(a.get("stored") or "")).name
            name = str(a.get("name") or stored).strip()
            if stored:
                clean_attachments.append({"stored": stored, "name": name})

    res = register_test_case(
        code=code,
        title=title,
        module=module,
        steps=clean_steps,
        vars=clean_vars,
        pytest_path=pytest_path,
        status=status,
        description=str(body.get("description") or ""),
        priority=raw_priority,
        tags=clean_tags,
        workspace_id=ws,
    )
    if clean_attachments is not None:
        db_conn = get_connection()
        try:
            db_conn.execute(
                "DELETE FROM test_data WHERE tc_id = ? AND key = 'attachments' AND workspace_id = ?",
                (res["id"], ws),
            )
            if clean_attachments:
                db_conn.execute(
                    "INSERT INTO test_data (tc_id, key, value, workspace_id) VALUES (?, ?, ?, ?)",
                    (res["id"], "attachments", json.dumps(clean_attachments), ws),
                )
            db_conn.commit()
        finally:
            db_conn.close()
    return {"ok": True, **res, "attachments": clean_attachments or []}


@app.get("/api/scenarios/version")
def scenarios_version():
    """Sidik jari ringan data TC workspace aktif + run terbaru. Dipoll UI (±8s)
    supaya daftar Application/TC/hasil run ter-refresh otomatis tanpa hard refresh."""
    ws = resolve_workspace()
    db = get_connection()
    try:
        tc = db.execute("SELECT COUNT(*), COALESCE(MAX(updated_at),''), COALESCE(MAX(id),0), "
                        "COALESCE(GROUP_CONCAT(status),'') FROM test_cases WHERE workspace_id = ?", (ws,)).fetchone()
        st = db.execute("SELECT COUNT(*), COALESCE(MAX(id),0) FROM test_steps WHERE workspace_id = ?", (ws,)).fetchone()
        vr = db.execute("SELECT COUNT(*), COALESCE(MAX(id),0) FROM test_vars WHERE workspace_id = ?", (ws,)).fetchone()
        td = db.execute("SELECT COUNT(*), COALESCE(MAX(id),0) FROM test_data WHERE workspace_id = ?", (ws,)).fetchone()
    finally:
        db.close()
    names = [d.name for d in RUNS.iterdir() if d.is_dir()] if RUNS.exists() else []
    latest_run = max((n for n in names if n[:1].isdigit()), default="")
    raw = f"{tc}|{st}|{vr}|{td}|{latest_run}|{len(names)}"
    return {"v": hashlib.md5(raw.encode()).hexdigest()}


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
        "vars": [{"key": r[0], "value": secrets_crypto.decrypt_var(r[1])} for r in vars_],
        "steps": [{"seq": r[0], "action": r[1], "test_data": r[2], "expected": r[3]}
                  for r in steps],
    }


@app.put("/api/scenarios/{code}")
def update_scenario(code: str, body: dict = Body(...)):
    """Simpan edit test data (vars) & step dari panel dashboard.

    Body: {"vars": {key: value}, "steps": [{action, test_data, expected}]}
    Bagian yang tidak dikirim tidak diubah. Hanya DB (bukan seed JSON).
    """
    ws = resolve_workspace()
    db = get_connection()
    row = db.execute("SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?",
                     (code, ws)).fetchone()
    if not row:
        db.close()
        raise HTTPException(404, "Scenario tidak ditemukan")
    tc_id = row[0]
    if isinstance(body.get("vars"), dict):
        db.execute("DELETE FROM test_vars WHERE tc_id = ?", (tc_id,))
        for k, v in body["vars"].items():
            enc_v = secrets_crypto.encrypt_var(str(k), "" if v is None else str(v))
            db.execute(
                "INSERT INTO test_vars (tc_id, key, value, workspace_id) VALUES (?, ?, ?, ?)",
                (tc_id, str(k), enc_v, ws),
            )
    if isinstance(body.get("steps"), list):
        db.execute("DELETE FROM test_steps WHERE tc_id = ?", (tc_id,))
        for seq, st in enumerate(body["steps"], 1):
            db.execute(
                "INSERT INTO test_steps (tc_id, seq, action, test_data, expected, workspace_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tc_id, seq, st.get("action", ""), st.get("test_data", ""),
                 st.get("expected", ""), ws),
            )
    db.execute("UPDATE test_cases SET updated_at = ? WHERE id = ?",
               (time.strftime("%Y-%m-%dT%H:%M:%S"), tc_id))
    db.commit()
    db.close()
    return {"ok": True}


@app.post("/api/scenarios/{code}/approve")
def approve_scenario(code: str):
    """Setujui Draft TC menjadi active di workspace aktif (anti lintas-workspace)."""
    ws = resolve_workspace()
    try:
        res = approve_test_case(code, workspace_id=ws)
    except ValueError:
        raise HTTPException(404, "Scenario tidak ditemukan")
    return {"ok": True, **res}


@app.delete("/api/scenarios/{code}")
def reject_scenario(code: str):
    """Tolak & hapus Draft TC di workspace aktif (404 lintas workspace, 409 jika sudah active)."""
    ws = resolve_workspace()
    try:
        res = reject_test_case(code, workspace_id=ws)
    except ValueError:
        raise HTTPException(404, "Scenario tidak ditemukan")
    except PermissionError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True, **res}


# ---------- Workspace QA Tracker ----------
@app.get("/api/qa/tracker")
def qa_tracker():
    """Return workspace-isolated QA coverage summary, recent pass rate, and qa_notes."""
    ws = resolve_workspace()
    con = get_connection()
    try:
        rows = con.execute(
            "SELECT status, module, priority, tags FROM test_cases WHERE workspace_id = ?",
            (ws,),
        ).fetchall()
    finally:
        con.close()

    total_tcs = len(rows)
    active_tcs = 0
    draft_tcs = 0
    apps: set[str] = set()
    by_priority = {"critical": 0, "high": 0, "normal": 0, "low": 0}
    by_tag: dict[str, int] = {}
    for status, module, priority, raw_tags in rows:
        if status == "active":
            active_tcs += 1
        else:
            draft_tcs += 1
        if module:
            apps.add(str(module).strip())
        p = str(priority or "normal").strip().lower()
        if p in by_priority:
            by_priority[p] += 1
        else:
            by_priority["normal"] += 1
        try:
            parsed_tags = json.loads(raw_tags or "[]")
            if isinstance(parsed_tags, list):
                for t in parsed_tags:
                    tl = str(t or "").strip().lower()
                    if tl:
                        by_tag[tl] = by_tag.get(tl, 0) + 1
        except (TypeError, json.JSONDecodeError):
            pass

    passed_runs = 0
    failed_runs = 0
    if RUNS.exists():
        dirs = sorted((d for d in RUNS.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
        for d in dirs[:50]:
            meta = _load_meta(d)
            if not meta or meta.get("workspace_id", "default") != ws:
                continue
            st = str(meta.get("status") or "").lower()
            if st == "passed":
                passed_runs += 1
            elif st in ("failed", "error"):
                failed_runs += 1
    total_runs = passed_runs + failed_runs
    pass_rate = round(passed_runs * 100.0 / total_runs, 1) if total_runs else None

    notes = list_qa_notes(limit=50, workspace_id=ws)
    open_notes = sum(1 for n in notes if n.get("status") == "open")
    return {
        "workspace_id": ws,
        "summary": {
            "total_tcs": total_tcs,
            "active_tcs": active_tcs,
            "draft_tcs": draft_tcs,
            "applications": len(apps),
            "by_priority": by_priority,
            "by_tag": by_tag,
            "passed_runs": passed_runs,
            "failed_runs": failed_runs,
            "total_runs": total_runs,
            "pass_rate": pass_rate,
            "open_notes": open_notes,
        },
        "notes": notes,
    }


@app.post("/api/qa/notes", status_code=201)
def create_qa_note(body: dict = Body(...)):
    """Add a workspace-scoped QA note (bug / lesson / note)."""
    ws = resolve_workspace()
    try:
        note = add_qa_note(
            summary=body.get("summary"),
            module=body.get("module") or "",
            tc_code=body.get("tc_code") or "",
            category=body.get("category") or "note",
            workspace_id=ws,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "note": note}


@app.patch("/api/qa/notes/{note_id}")
def patch_qa_note(note_id: int, body: dict = Body(...)):
    """Toggle QA note status ('open' | 'resolved') within active workspace."""
    ws = resolve_workspace()
    status = str(body.get("status") or "").strip().lower()
    if status not in ("open", "resolved"):
        raise HTTPException(400, "status harus 'open' atau 'resolved'")
    try:
        note = update_qa_note_status(note_id, status, workspace_id=ws)
    except ValueError:
        raise HTTPException(404, "QA note tidak ditemukan")
    return {"ok": True, "note": note}


@app.delete("/api/qa/notes/{note_id}")
def remove_qa_note(note_id: int):
    """Delete a QA note strictly inside active workspace."""
    ws = resolve_workspace()
    deleted = delete_qa_note(note_id, workspace_id=ws)
    if not deleted:
        raise HTTPException(404, "QA note tidak ditemukan")
    return {"ok": True, "id": note_id}


@app.get("/api/scenarios/{code}/script")
def get_scenario_script(code: str):
    """Read-only view of a test case's pytest script, jailed to the active workspace."""
    ws = resolve_workspace()
    con = get_connection()
    try:
        row = con.execute(
            "SELECT tc.code, d.value FROM test_cases tc "
            "LEFT JOIN test_data d ON d.tc_id = tc.id AND d.key = 'pytest_path' AND d.workspace_id = ? "
            "WHERE tc.code = ? AND tc.workspace_id = ?",
            (ws, code, ws),
        ).fetchone()
    finally:
        con.close()
    if not row:
        raise HTTPException(404, f"Test case '{code}' not found in active workspace")
    raw_pp = row[1]
    if not raw_pp:
        raise HTTPException(404, f"No pytest_path registered for '{code}'")
    try:
        pytest_path = json.loads(raw_pp)
    except Exception:
        pytest_path = str(raw_pp).strip('"')
    pytest_path = str(pytest_path or "").strip()
    file_part = pytest_path.split("::", 1)[0].strip()
    while file_part.startswith("./"):
        file_part = file_part[2:]
    if not file_part or ".." in Path(file_part).parts:
        raise HTTPException(403, "Invalid script path")
    allowed_root = (ROOT / "tests" / ws).resolve() if ws != "default" else (ROOT / "tests").resolve()
    target = (ROOT / file_part).resolve()
    if not target.is_relative_to(allowed_root) or target.suffix != ".py":
        raise HTTPException(403, "Access denied outside workspace test directory")
    if not target.is_file():
        raise HTTPException(404, f"Script file not found: {file_part}")
    content = target.read_text(encoding="utf-8", errors="replace")
    return {
        "code": code,
        "pytest_path": pytest_path,
        "file": file_part,
        "content": content,
        "lines": len(content.splitlines()),
    }


@app.get("/api/workspace/vars")
def api_list_workspace_vars():
    """List masked workspace-level env vars and secrets."""
    ws = resolve_workspace()
    return {"workspace_id": ws, "vars": list_workspace_vars(ws, decrypt=False)}


@app.put("/api/workspace/vars")
def api_put_workspace_var(body: dict = Body(...)):
    """Create or update a workspace-level env var/secret (encrypted at rest when secret)."""
    ws = resolve_workspace()
    key = body.get("key")
    value = body.get("value")
    is_secret = bool(body.get("is_secret", False))
    try:
        saved = set_workspace_var(key, value, is_secret=is_secret, workspace_id=ws)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "var": saved, "vars": list_workspace_vars(ws, decrypt=False)}


@app.delete("/api/workspace/vars/{key}")
def api_delete_workspace_var(key: str):
    """Delete a workspace-level env var/secret strictly inside active workspace."""
    ws = resolve_workspace()
    if not delete_workspace_var(key, workspace_id=ws):
        raise HTTPException(404, f"Variable '{key}' not found")
    return {"ok": True, "vars": list_workspace_vars(ws, decrypt=False)}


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

    ws = resolve_workspace()
    ok_mail, detail_mail = cms.check_workspace_entitlement(ws, "email_report")
    if not ok_mail:
        raise HTTPException(403, detail_mail)
    rp = cms.get_workspace_reporting_policy(ws)
    return HTMLResponse(build_run_report_html(run_dir, policy=rp))


@app.get("/api/smtp")
def api_get_smtp():
    """Return workspace custom SMTP settings (password masked) + default recipient."""
    cfg = get_workspace_smtp()
    default_to = (os.environ.get("SMTP_DEFAULT_TO") or "").strip()
    if not cfg:
        return {"configured": False, "host": "", "port": 465, "username": "", "has_password": False, "default_to": default_to}
    return {
        "configured": bool(cfg.get("host") and cfg.get("username") and cfg.get("password")),
        "host": cfg["host"],
        "port": int(cfg["port"]),
        "username": cfg["username"],
        "has_password": bool(cfg.get("password")),
        "default_to": default_to,
    }


@app.put("/api/smtp")
def api_put_smtp(body: dict = Body(...)):
    """Save custom SMTP configuration for the active workspace."""
    host = str(body.get("host") or "").strip()
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    try:
        port = int(body.get("port") or 465)
    except (TypeError, ValueError):
        raise HTTPException(400, "SMTP port harus berupa angka")
    if not host or not username or not (1 <= port <= 65535):
        raise HTTPException(400, "SMTP host, port, dan sender email wajib diisi")
    existing = get_workspace_smtp()
    if not password.replace(" ", "") and not (existing and existing.get("password")):
        raise HTTPException(400, "SMTP password wajib diisi")
    saved = set_workspace_smtp(host=host, port=port, username=username, password=password)
    return {
        "ok": True,
        "configured": True,
        "host": saved["host"],
        "port": int(saved["port"]),
        "username": saved["username"],
        "has_password": True,
    }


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

    ws = resolve_workspace()
    ok_mail, detail_mail = cms.check_workspace_entitlement(ws, "email_report")
    if not ok_mail:
        raise HTTPException(403, detail_mail)
    rp = cms.get_workspace_reporting_policy(ws)
    allow_shot = bool(rp.get("screenshot", True)) and bool(body.get("include_screenshot", True))
    allow_vid = bool(rp.get("video", True)) and bool(body.get("include_video", True))

    subject = body.get("subject") or f"Execution Report - {run_id}"
    html_body = body.get("html_body") or ""
    standalone_html = body.get("standalone_html") or ""
    default_to = (os.environ.get("SMTP_DEFAULT_TO") or "").strip()
    recipients = body.get("recipients") or ([default_to] if default_to else [])
    if isinstance(recipients, str):
        recipients = [r.strip() for r in recipients.split(",") if r.strip()]
    if not recipients:
        raise HTTPException(400, "Recipient email wajib diisi (atau set SMTP_DEFAULT_TO di env)")
    smtp_mode = str(body.get("smtp_mode") or "mahyrai").strip().lower()
    custom_smtp = get_workspace_smtp(ws) if smtp_mode == "custom" else None
    if smtp_mode == "custom" and not (custom_smtp and custom_smtp.get("host") and custom_smtp.get("username") and custom_smtp.get("password")):
        raise HTTPException(400, "Custom SMTP belum dikonfigurasi untuk workspace ini")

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
                    if ext == ".mp4" and not allow_vid:
                        standalone_html = standalone_html.replace(ref, "#")
                        continue
                    if ext in (".png", ".jpg", ".jpeg") and not allow_shot:
                        standalone_html = standalone_html.replace(ref, "#")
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

            if custom_smtp:
                sender = custom_smtp["username"]
                smtp_host = custom_smtp["host"]
                smtp_port = int(custom_smtp["port"])
                smtp_pass = (custom_smtp["password"] or "").replace(" ", "")
            else:
                sender = (os.environ.get("SMTP_USER") or "").strip()
                smtp_host = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
                smtp_port = int(os.environ.get("SMTP_PORT") or 465)
                smtp_pass = (os.environ.get("SMTP_PASSWORD") or "").replace(" ", "")
            if not sender or not smtp_pass:
                print(f"[ack] skipped run={run_id}: SMTP_USER/SMTP_PASSWORD env var is not set", flush=True)
                return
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

            if smtp_port == 465:
                with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as srv:
                    srv.login(sender, smtp_pass)
                    srv.sendmail(sender, recipients, msg.as_string())
            else:
                with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as srv:
                    srv.ehlo()
                    srv.starttls()
                    srv.ehlo()
                    srv.login(sender, smtp_pass)
                    srv.sendmail(sender, recipients, msg.as_string())
            print(f"[ack] sent run={run_id} size={len(standalone_html)//1024}KB -> {recipients}", flush=True)
        except Exception as exc:
            print(f"[ack] gagal run={run_id}: {exc}", flush=True)

    threading.Thread(target=_deliver, daemon=True).start()
    return {"ok": True, "queued": True, "recipients": recipients}
