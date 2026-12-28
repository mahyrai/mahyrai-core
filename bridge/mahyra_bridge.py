#!/usr/bin/env python3
"""Mahyra BYOD Local Device Bridge — zero-dependency Android/Appium relay CLI.

Connects a locally plugged-in phone + local Appium server (127.0.0.1:4723) to a
workspace on mahyrAI cloud/production using outbound HTTPS long-polling.

Usage:
    python3 mahyra_bridge.py --server https://mahyr-server.tail046b84.ts.net --token mhr_xxx
"""
from __future__ import annotations

import argparse
import base64
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_HOP_BY_HOP = {"host", "content-length", "connection", "transfer-encoding", "keep-alive"}


def validate_loopback_appium_url(url: str) -> str:
    """Ensure --appium targets loopback only so the bridge cannot act as an SSRF proxy."""
    clean = (url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported Appium URL scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback Appium host {host!r}; only localhost/127.0.0.1/::1 allowed"
        )
    return clean


def parse_adb_devices(output: str) -> list[dict]:
    """Parse `adb devices -l` stdout into normalized device dicts."""
    devices: list[dict] = []
    for line in (output or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if state == "List":
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        devices.append({
            "serial": serial,
            "model": model,
            "state": state,
            "platform": "android",
        })
    return devices


def discover_local_devices() -> list[dict]:
    """Discover Android devices attached to this machine via adb."""
    adb = shutil.which("adb")
    if not adb:
        return []
    try:
        proc = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True, timeout=5)
        return parse_adb_devices(proc.stdout)
    except Exception:
        return []


def check_appium_ready(appium_url: str, timeout: float = 2.0) -> bool:
    """Return True if local Appium responds HTTP 200 on /status."""
    try:
        req = urllib.request.Request(f"{appium_url}/status", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def parse_appium_port(appium_url: str) -> int:
    """Extract port from local Appium URL (default: 4723)."""
    parsed = urllib.parse.urlparse(appium_url)
    return int(parsed.port) if parsed.port else 4723


def maybe_start_appium(appium_url: str, wait_sec: float = 8.0) -> subprocess.Popen | None:
    """Start local loopback Appium automatically if not already listening."""
    if check_appium_ready(appium_url):
        return None
    appium_bin = shutil.which("appium")
    port = parse_appium_port(appium_url)
    if not appium_bin:
        print(
            f"[bridge] appium not found in PATH; install or start Appium manually on :{port}",
            file=sys.stderr,
            flush=True,
        )
        return None
    print(f"[bridge] starting local Appium on 127.0.0.1:{port}...", flush=True)
    proc = subprocess.Popen(
        [appium_bin, "--address", "127.0.0.1", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + max(1.0, float(wait_sec))
    while time.time() < deadline:
        if proc.poll() is not None:
            print("[bridge] local Appium exited early", file=sys.stderr, flush=True)
            return None
        if check_appium_ready(appium_url, timeout=1.0):
            print(f"[bridge] local Appium ready on 127.0.0.1:{port}", flush=True)
            return proc
        time.sleep(0.5)
    print(f"[bridge] local Appium still starting on :{port} (continuing)", flush=True)
    return proc


def forward_to_appium(appium_url: str, req_item: dict, timeout: float = 90.0) -> dict:
    """Forward a single relayed HTTP request to local Appium and return encoded response."""
    method = str(req_item.get("method") or "GET").upper()
    rel_path = "/" + str(req_item.get("path") or "").lstrip("/")
    target = f"{appium_url}{rel_path}"
    raw_headers = req_item.get("headers") or {}
    headers = {
        str(k): str(v)
        for k, v in raw_headers.items()
        if str(k).lower() not in _HOP_BY_HOP
    }
    body_b64 = str(req_item.get("body_b64") or "")
    body = base64.b64decode(body_b64.encode("ascii")) if body_b64 else None
    if method in ("GET", "HEAD"):
        body = None

    u_req = urllib.request.Request(target, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(u_req, timeout=timeout) as resp:
            r_body = resp.read()
            r_headers = {
                k.lower(): v for k, v in resp.headers.items() if k.lower() not in _HOP_BY_HOP
            }
            return {
                "status": int(resp.status),
                "headers": r_headers,
                "body_b64": base64.b64encode(r_body).decode("ascii"),
            }
    except urllib.error.HTTPError as exc:
        r_body = exc.read() or b""
        r_headers = {
            k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])
            if k.lower() not in _HOP_BY_HOP
        }
        return {
            "status": int(exc.code),
            "headers": r_headers,
            "body_b64": base64.b64encode(r_body).decode("ascii"),
        }
    except Exception as exc:
        err = json.dumps({"error": f"Local Appium unreachable: {exc}"}).encode("utf-8")
        return {
            "status": 502,
            "headers": {"content-type": "application/json"},
            "body_b64": base64.b64encode(err).decode("ascii"),
        }


def _api_request(server: str, token: str, method: str, path: str, payload: dict | None = None, timeout: float = 35.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"X-Workspace-Key": token}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server}{path}", data=data, headers=headers, method=method)
    return urllib.request.urlopen(req, timeout=timeout)


def _heartbeat_worker(server: str, token: str, appium_url: str, host: str, stop_ev: threading.Event, interval: float):
    while not stop_ev.is_set():
        devs = discover_local_devices()
        appium_ok = check_appium_ready(appium_url)
        try:
            with _api_request(
                server,
                token,
                "POST",
                "/api/bridge/heartbeat",
                {"devices": devs, "appium_ok": appium_ok, "host": host},
                timeout=10.0,
            ):
                pass
            print(
                f"[bridge] heartbeat ok | appium={'UP' if appium_ok else 'DOWN'} | devices={len(devs)}",
                flush=True,
            )
        except Exception as exc:
            print(f"[bridge] heartbeat failed: {exc}", file=sys.stderr, flush=True)
        stop_ev.wait(interval)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mahyra BYOD Local Device Bridge (Android/Appium)")
    parser.add_argument("--server", required=True, help="mahyrAI server URL (e.g. https://...)")
    parser.add_argument("--token", required=True, help="Workspace access key (mhr_...)")
    parser.add_argument("--appium", default="http://127.0.0.1:4723", help="Local loopback Appium URL")
    parser.add_argument("--interval", type=float, default=10.0, help="Heartbeat interval in seconds")
    parser.add_argument("--no-auto-appium", action="store_true", help="Do not auto-start local Appium")
    args = parser.parse_args(argv)

    server = args.server.strip().rstrip("/")
    token = args.token.strip()
    appium_url = validate_loopback_appium_url(args.appium)
    host = socket.gethostname()
    stop_ev = threading.Event()
    appium_proc = None if args.no_auto_appium else maybe_start_appium(appium_url)

    print(f"[bridge] connecting to {server} (local Appium: {appium_url}, host: {host})", flush=True)
    hb = threading.Thread(
        target=_heartbeat_worker,
        args=(server, token, appium_url, host, stop_ev, max(3.0, args.interval)),
        daemon=True,
    )
    hb.start()

    try:
        while not stop_ev.is_set():
            try:
                with _api_request(server, token, "GET", "/api/bridge/poll?timeout=20", timeout=30.0) as resp:
                    if resp.status == 204:
                        continue
                    req_item = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    print("[bridge] ERROR: invalid workspace token (401)", file=sys.stderr, flush=True)
                    return 2
                time.sleep(2.0)
                continue
            except Exception as exc:
                print(f"[bridge] poll error: {exc}", file=sys.stderr, flush=True)
                time.sleep(2.0)
                continue

            req_id = req_item.get("id")
            if not req_id:
                continue
            result = forward_to_appium(appium_url, req_item)
            try:
                with _api_request(
                    server,
                    token,
                    "POST",
                    f"/api/bridge/respond/{req_id}",
                    result,
                    timeout=30.0,
                ):
                    pass
            except Exception as exc:
                print(f"[bridge] respond error for {req_id}: {exc}", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        print("\n[bridge] disconnecting...", flush=True)
    finally:
        stop_ev.set()
        try:
            with _api_request(server, token, "POST", "/api/bridge/disconnect", {}, timeout=5.0):
                pass
        except Exception:
            pass
        if appium_proc is not None and appium_proc.poll() is None:
            try:
                appium_proc.terminate()
                appium_proc.wait(timeout=3.0)
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
