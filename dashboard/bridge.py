"""Workspace-isolated HTTP long-polling relay for BYOD local mobile devices (Appium)."""
from __future__ import annotations

import base64
import queue
import secrets
import threading
import time
import uuid
from typing import Optional

INTERNAL_PROXY_SECRET = secrets.token_urlsafe(32)
BRIDGE_TTL_SEC = 45.0
_MAX_DEVICES = 16


class BridgeHub:
    """In-memory relay mapping workspace_id -> connected bridge client & Appium queue."""

    def __init__(self, ttl_sec: float = BRIDGE_TTL_SEC) -> None:
        self._ttl = float(ttl_sec)
        self._lock = threading.Lock()
        self._clients: dict[str, dict] = {}
        self._pending: dict[str, dict] = {}

    def _ensure_client(self, ws_id: str) -> dict:
        entry = self._clients.get(ws_id)
        if entry is None:
            entry = {
                "connected": False,
                "appium_ok": False,
                "host": "",
                "last_seen": 0.0,
                "devices": [],
                "queue": queue.Queue(),
            }
            self._clients[ws_id] = entry
        return entry

    def heartbeat(
        self,
        ws_id: str,
        devices: list[dict],
        *,
        appium_ok: bool = True,
        host: str = "",
    ) -> dict:
        clean_host = (host or "").strip()[:120]
        sanitized: list[dict] = []
        for raw in (devices or [])[:_MAX_DEVICES]:
            if not isinstance(raw, dict):
                continue
            serial = str(raw.get("serial") or "").strip()[:120]
            if not serial:
                continue
            plat = str(raw.get("platform") or "android").strip().lower()
            if plat not in ("android", "ios"):
                plat = "android"
            sanitized.append({
                "serial": serial,
                "model": str(raw.get("model") or "").strip()[:120],
                "state": str(raw.get("state") or "device").strip()[:40],
                "platform": plat,
                "source": "bridge",
                "host": clean_host,
            })
        now = time.time()
        with self._lock:
            entry = self._ensure_client(ws_id)
            entry["connected"] = True
            entry["appium_ok"] = bool(appium_ok)
            entry["host"] = clean_host
            entry["last_seen"] = now
            entry["devices"] = sanitized
        return self.status(ws_id)

    def touch(self, ws_id: str) -> None:
        now = time.time()
        with self._lock:
            entry = self._ensure_client(ws_id)
            entry["connected"] = True
            entry["last_seen"] = now

    def disconnect(self, ws_id: str) -> None:
        to_wake: list[dict] = []
        with self._lock:
            entry = self._clients.get(ws_id)
            if entry is not None:
                entry["connected"] = False
                entry["appium_ok"] = False
                entry["devices"] = []
                entry["last_seen"] = 0.0
                while True:
                    try:
                        entry["queue"].get_nowait()
                    except queue.Empty:
                        break
            for req_id in [k for k, v in self._pending.items() if v["ws_id"] == ws_id]:
                to_wake.append(self._pending.pop(req_id))
        for item in to_wake:
            item["response"] = (
                503,
                {"content-type": "application/json"},
                b'{"error":"Bridge disconnected"}',
            )
            item["event"].set()

    def is_connected(self, ws_id: str) -> bool:
        now = time.time()
        with self._lock:
            entry = self._clients.get(ws_id)
            if not entry or not entry["connected"]:
                return False
            return (now - float(entry["last_seen"])) <= self._ttl

    def list_devices(self, ws_id: str, platform: str = "") -> list[dict]:
        plat = (platform or "").strip().lower()
        now = time.time()
        with self._lock:
            entry = self._clients.get(ws_id)
            if not entry or not entry["connected"]:
                return []
            if (now - float(entry["last_seen"])) > self._ttl:
                return []
            devs = list(entry["devices"])
        if plat:
            return [dict(d) for d in devs if d.get("platform") == plat]
        return [dict(d) for d in devs]

    def status(self, ws_id: str) -> dict:
        now = time.time()
        with self._lock:
            entry = self._clients.get(ws_id)
            if not entry or not entry["connected"] or (now - float(entry["last_seen"])) > self._ttl:
                return {
                    "connected": False,
                    "workspace_id": ws_id,
                    "appium_ok": False,
                    "host": "",
                    "last_seen": None,
                    "devices": [],
                }
            return {
                "connected": True,
                "workspace_id": ws_id,
                "appium_ok": bool(entry["appium_ok"]),
                "host": entry["host"],
                "last_seen": entry["last_seen"],
                "devices": [dict(d) for d in entry["devices"]],
            }

    def should_use_bridge(self, ws_id: str, udid: Optional[str] = None) -> bool:
        if not self.is_connected(ws_id):
            return False
        devs = self.list_devices(ws_id)
        if udid:
            return any(d.get("serial") == udid and d.get("state") == "device" for d in devs)
        return any(d.get("state") == "device" for d in devs)

    def enqueue_and_wait(
        self,
        ws_id: str,
        method: str,
        path: str,
        headers: dict[str, str],
        body: bytes,
        timeout: float = 120.0,
    ) -> tuple[int, dict[str, str], bytes]:
        if not self.is_connected(ws_id):
            return (503, {"content-type": "application/json"}, b'{"error":"Bridge offline"}')

        req_id = uuid.uuid4().hex
        event = threading.Event()
        waiter: dict = {"ws_id": ws_id, "event": event, "response": None}
        payload = {
            "id": req_id,
            "method": method.upper(),
            "path": path,
            "headers": dict(headers or {}),
            "body_b64": base64.b64encode(body or b"").decode("ascii"),
        }
        with self._lock:
            entry = self._ensure_client(ws_id)
            self._pending[req_id] = waiter
            entry["queue"].put(payload)

        if not event.wait(timeout=timeout):
            with self._lock:
                self._pending.pop(req_id, None)
            return (504, {"content-type": "application/json"}, b'{"error":"Bridge request timed out"}')

        resp = waiter.get("response")
        if resp is None:
            return (502, {"content-type": "application/json"}, b'{"error":"Empty bridge response"}')
        return resp

    def poll_next(self, ws_id: str, timeout: float = 25.0) -> Optional[dict]:
        self.touch(ws_id)
        with self._lock:
            q = self._ensure_client(ws_id)["queue"]
        try:
            return q.get(timeout=max(0.1, float(timeout)))
        except queue.Empty:
            return None

    def resolve_request(
        self,
        ws_id: str,
        req_id: str,
        status: int,
        headers: dict[str, str],
        body_b64: str,
    ) -> bool:
        with self._lock:
            waiter = self._pending.get(req_id)
            if not waiter or waiter["ws_id"] != ws_id:
                return False
            self._pending.pop(req_id, None)
        try:
            raw_body = base64.b64decode((body_b64 or "").encode("ascii")) if body_b64 else b""
        except Exception:
            raw_body = b""
        clean_headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        waiter["response"] = (int(status), clean_headers, raw_body)
        waiter["event"].set()
        return True


def internal_appium_url(ws_id: str, port: int) -> str:
    """Return loopback-only Appium URL routed through the workspace bridge relay."""
    return f"http://127.0.0.1:{int(port)}/internal/bridge/{INTERNAL_PROXY_SECRET}/{ws_id}"


hub = BridgeHub()
