"""Workspace key auth & Super-User Admin Key guard (CORE-03)."""
from __future__ import annotations

import hmac
import os
import secrets
from typing import Optional

from fastapi import Request

import db as tc_db

WS_COOKIE = "mahyrai_ws_key"
ADMIN_COOKIE = "mahyrai_admin_key"


def generate_access_key() -> str:
    return "mhr_" + secrets.token_urlsafe(18)


def auth_required() -> bool:
    return os.environ.get("MAHYRAI_REQUIRE_AUTH", "0").strip() == "1"


def admin_key_value() -> str:
    return os.environ.get("MAHYRAI_ADMIN_KEY", "").strip()


def is_admin_authorized(request: Request) -> bool:
    expected = admin_key_value()
    if not expected:
        return True
    provided = (
        request.headers.get("x-admin-key")
        or request.cookies.get(ADMIN_COOKIE)
        or ""
    ).strip()
    return bool(provided) and hmac.compare_digest(provided, expected)


def lookup_workspace_by_key(access_key: str) -> Optional[str]:
    clean = (access_key or "").strip()
    if not clean:
        return None
    conn = tc_db.get_connection()
    try:
        row = conn.execute(
            "SELECT id FROM workspaces WHERE access_key = ?",
            (clean,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def workspace_from_request(request: Request) -> Optional[str]:
    key = (
        request.headers.get("x-workspace-key")
        or request.cookies.get(WS_COOKIE)
        or ""
    ).strip()
    if not key:
        return None
    return lookup_workspace_by_key(key)
