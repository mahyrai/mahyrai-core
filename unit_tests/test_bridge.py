"""Unit tests for BYOD Local Device Bridge (Fase 1 Android/Appium relay)."""
from __future__ import annotations

import asyncio
import base64
import json
import threading
import time

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from bridge import mahyra_bridge
from dashboard import app as dash_app, bridge
from tests import mobile_helpers


def test_bridge_hub_tenant_isolation_and_ttl():
    hub = bridge.BridgeHub(ttl_sec=0.15)
    hub.heartbeat(
        "ws-a",
        [{"serial": "SER-A1", "model": "Pixel_8", "state": "device", "platform": "android"}],
        appium_ok=True,
        host="laptop-a",
    )

    assert hub.is_connected("ws-a") is True
    assert hub.is_connected("ws-b") is False
    assert [d["serial"] for d in hub.list_devices("ws-a")] == ["SER-A1"]
    assert hub.list_devices("ws-b") == []
    assert hub.should_use_bridge("ws-a", "SER-A1") is True
    assert hub.should_use_bridge("ws-b", "SER-A1") is False

    time.sleep(0.2)
    assert hub.is_connected("ws-a") is False
    assert hub.list_devices("ws-a") == []


def test_bridge_hub_roundtrip_and_anti_idor():
    hub = bridge.BridgeHub(ttl_sec=30.0)
    hub.heartbeat(
        "ws-a",
        [{"serial": "SER-A1", "model": "Pixel_8", "state": "device", "platform": "android"}],
        appium_ok=True,
        host="laptop-a",
    )
    result_box: dict = {}

    def _caller():
        result_box["res"] = hub.enqueue_and_wait(
            "ws-a",
            "POST",
            "/session",
            {"content-type": "application/json"},
            b'{"capabilities":{}}',
            timeout=3.0,
        )

    t = threading.Thread(target=_caller)
    t.start()

    polled = hub.poll_next("ws-a", timeout=2.0)
    assert polled is not None
    assert polled["method"] == "POST"
    assert polled["path"] == "/session"
    assert base64.b64decode(polled["body_b64"]) == b'{"capabilities":{}}'

    # Another workspace must NOT be able to resolve ws-a's pending request
    assert hub.resolve_request("ws-b", polled["id"], 200, {}, "") is False

    ok_body = base64.b64encode(b'{"value":{"sessionId":"s123"}}').decode("ascii")
    assert hub.resolve_request("ws-a", polled["id"], 200, {"content-type": "application/json"}, ok_body) is True
    t.join(timeout=2.0)

    status_code, headers, body = result_box["res"]
    assert status_code == 200
    assert headers["content-type"] == "application/json"
    assert json.loads(body) == {"value": {"sessionId": "s123"}}


def test_bridge_internal_proxy_route():
    def _mk_req(method: str, path: str, query: str = "", body: bytes = b"") -> Request:
        async def _recv():
            return {"type": "http.request", "body": body, "more_body": False}

        return Request(
            {
                "type": "http",
                "method": method,
                "path": path,
                "query_string": query.encode("utf-8"),
                "headers": [(b"content-type", b"application/json")],
            },
            _recv,
        )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            dash_app.bridge_internal_proxy(
                "wrong-secret",
                "ws-proxy",
                "status",
                _mk_req("GET", "/internal/bridge/wrong-secret/ws-proxy/status"),
            )
        )
    assert exc.value.status_code == 403

    ws = "ws-proxy-test"
    bridge.hub.heartbeat(
        ws,
        [{"serial": "SER-P1", "model": "Galaxy_S24", "state": "device", "platform": "android"}],
        appium_ok=True,
        host="laptop-p",
    )
    stop_flag = threading.Event()

    def _responder():
        while not stop_flag.is_set():
            item = bridge.hub.poll_next(ws, timeout=0.5)
            if item:
                body_b64 = base64.b64encode(b'{"value":{"ready":true}}').decode("ascii")
                bridge.hub.resolve_request(
                    ws,
                    item["id"],
                    200,
                    {"content-type": "application/json"},
                    body_b64,
                )
                return

    t = threading.Thread(target=_responder, daemon=True)
    t.start()
    try:
        r_ok = asyncio.run(
            dash_app.bridge_internal_proxy(
                bridge.INTERNAL_PROXY_SECRET,
                ws,
                "status",
                _mk_req("GET", f"/internal/bridge/{bridge.INTERNAL_PROXY_SECRET}/{ws}/status"),
            )
        )
        assert r_ok.status_code == 200
        assert json.loads(r_ok.body) == {"value": {"ready": True}}
    finally:
        stop_flag.set()
        bridge.hub.disconnect(ws)
        t.join(timeout=2.0)


def test_mahyra_bridge_cli_helpers():
    sample = (
        "List of devices attached\n"
        "R58M123456\tdevice usb:1-1 product:dm1q model:SM_S911B device:dm1q\n"
        "emulator-5554\toffline\n"
    )
    devs = mahyra_bridge.parse_adb_devices(sample)
    assert len(devs) == 2
    assert devs[0] == {
        "serial": "R58M123456",
        "model": "SM_S911B",
        "state": "device",
        "platform": "android",
    }
    assert devs[1]["serial"] == "emulator-5554"
    assert devs[1]["state"] == "offline"

    assert mahyra_bridge.validate_loopback_appium_url("http://127.0.0.1:4723/") == "http://127.0.0.1:4723"
    assert mahyra_bridge.validate_loopback_appium_url("http://localhost:4723") == "http://localhost:4723"
    assert mahyra_bridge.parse_appium_port("http://127.0.0.1:4723") == 4723
    assert mahyra_bridge.parse_appium_port("http://localhost:4725") == 4725
    with pytest.raises(ValueError):
        mahyra_bridge.validate_loopback_appium_url("http://evil.example.com:4723")


def test_bridge_status_one_liner_command(monkeypatch, tmp_path):
    import db as tc_db

    monkeypatch.setattr(tc_db, "DB_PATH", tmp_path / "bridge_status.db")
    tok = tc_db.set_request_workspace("ws-oneliner")
    try:
        req = Request({
            "type": "http",
            "method": "GET",
            "path": "/api/bridge/status",
            "query_string": b"",
            "scheme": "https",
            "headers": [(b"host", b"mahyr.example.ts.net"), (b"x-forwarded-proto", b"https")],
        })
        res = dash_app.bridge_status(req)
        assert res["command"].startswith('curl -sSL -H "X-Workspace-Key: mhr_')
        assert "| python3 - --server https://mahyr.example.ts.net --token mhr_" in res["command"]
        assert res["manual_command"].startswith("python3 mahyra_bridge.py --server https://mahyr.example.ts.net --token mhr_")
    finally:
        tc_db.reset_request_workspace(tok)


def test_mobile_helpers_get_appium_url(monkeypatch):
    monkeypatch.delenv("APPIUM_URL", raising=False)
    assert mobile_helpers.get_appium_url() == "http://127.0.0.1:4723"

    monkeypatch.setenv("APPIUM_URL", "http://127.0.0.1:8000/internal/bridge/sec/ws-a/")
    assert mobile_helpers.get_appium_url() == "http://127.0.0.1:8000/internal/bridge/sec/ws-a"
