"""Real user login (PBKDF2-SHA256 + session cookies), workspace key auth & admin guard."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections import deque
from typing import Optional

from fastapi import Request

import db as tc_db
from config.environments import get_cookie_suffix

WS_COOKIE = "mahyrai_ws_key"
ADMIN_COOKIE = "mahyrai_admin_key"
SESSION_COOKIE = "mahyrai_session"
SANDBOX_WS_COOKIE = "mahyrai_sandbox_ws"
SANDBOX_WORKSPACES: dict[str, str] = {
    "default": "enterprise",
    "sandbox-free": "free",
    "sandbox-bronze": "bronze",
    "sandbox-pro": "pro",
    "sandbox-enterprise": "enterprise",
}
SESSION_TTL_SEC = 7 * 24 * 3600


def session_cookie_name(env_name: str | None = None) -> str:
    return f"{SESSION_COOKIE}{get_cookie_suffix(env_name)}"


def ws_cookie_name(env_name: str | None = None) -> str:
    return f"{WS_COOKIE}{get_cookie_suffix(env_name)}"


def admin_cookie_name(env_name: str | None = None) -> str:
    return f"{ADMIN_COOKIE}{get_cookie_suffix(env_name)}"


def sandbox_ws_cookie_name(env_name: str | None = None) -> str:
    return f"{SANDBOX_WS_COOKIE}{get_cookie_suffix(env_name)}"

LOGIN_RATE_LIMIT_MAX = 5
LOGIN_RATE_LIMIT_WINDOW_SEC = 300
_login_failures: dict[str, deque[float]] = {}
_login_lock = threading.Lock()


def client_ip_from_request(request: Optional[Request]) -> str:
    """Return best-effort client IP, respecting X-Forwarded-For behind reverse proxies."""
    if request is None:
        return "local"
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "local"


def check_login_rate_limit(key: str) -> tuple[bool, int]:
    """Return (allowed, retry_after_sec) for a login rate-limit bucket."""
    now = time.time()
    cutoff = now - LOGIN_RATE_LIMIT_WINDOW_SEC
    with _login_lock:
        q = _login_failures.get(key)
        if not q:
            return True, 0
        while q and q[0] < cutoff:
            q.popleft()
        if not q:
            _login_failures.pop(key, None)
            return True, 0
        if len(q) >= LOGIN_RATE_LIMIT_MAX:
            retry_after = max(1, int(q[0] + LOGIN_RATE_LIMIT_WINDOW_SEC - now))
            return False, retry_after
        return True, 0


def record_login_failure(key: str) -> None:
    """Record a failed login attempt for rate limiting."""
    now = time.time()
    cutoff = now - LOGIN_RATE_LIMIT_WINDOW_SEC
    with _login_lock:
        q = _login_failures.setdefault(key, deque())
        while q and q[0] < cutoff:
            q.popleft()
        q.append(now)


def clear_login_failures(key: str) -> None:
    """Reset failed login counter on successful authentication."""
    with _login_lock:
        _login_failures.pop(key, None)


def generate_access_key() -> str:
    return "mhr_" + secrets.token_urlsafe(18)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        alg, salt, expected_hex = stored.split("$", 2)
        if alg != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def auth_required() -> bool:
    return os.environ.get("MAHYRAI_REQUIRE_AUTH", "0").strip() == "1"


def admin_key_value() -> str:
    return os.environ.get("MAHYRAI_ADMIN_KEY", "").strip()


def ensure_default_admin() -> None:
    """Seed initial superadmin user if users table is empty."""
    conn = tc_db.get_connection()
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if cnt == 0:
            pw = admin_key_value() or "mahyra-admin"
            now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            conn.execute(
                "INSERT INTO users (email, password_hash, role, workspace_id, created_at) "
                "VALUES (?, ?, 'superadmin', 'default', ?)",
                ("admin@mahyrai.local", hash_password(pw), now),
            )
            conn.commit()
    finally:
        conn.close()


WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")


def validate_workspace_id(workspace_id: str) -> str:
    clean = (workspace_id or "").strip()
    if not WORKSPACE_ID_RE.fullmatch(clean):
        raise ValueError(
            "Invalid workspace_id: use 2-48 lowercase letters, digits, hyphens, or underscores (e.g. 'rociana-ws'), not an email address"
        )
    return clean


def create_user(email: str, password: str, *, role: str = "user", workspace_id: str = "default") -> dict:
    clean_email = (email or "").strip().lower()
    if not clean_email or len(password or "") < 4:
        raise ValueError("Email/username and password (min 4 chars) are required")
    if role not in ("user", "superadmin"):
        raise ValueError("Role must be 'user' or 'superadmin'")
    clean_ws = validate_workspace_id(workspace_id or "default")
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn = tc_db.get_connection()
    try:
        conn.execute(
            "INSERT INTO users (email, password_hash, role, workspace_id, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (clean_email, hash_password(password), role, clean_ws, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id, email, role, workspace_id, created_at FROM users WHERE email = ?",
            (clean_email,),
        ).fetchone()
        return {"id": row[0], "email": row[1], "role": row[2], "workspace_id": row[3], "created_at": row[4]}
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise ValueError(f"User '{clean_email}' already exists")
        raise
    finally:
        conn.close()


def list_users() -> list[dict]:
    conn = tc_db.get_connection()
    try:
        ensure_default_admin()
        rows = conn.execute(
            "SELECT id, email, role, workspace_id, created_at FROM users ORDER BY id ASC"
        ).fetchall()
        return [
            {"id": r[0], "email": r[1], "role": r[2], "workspace_id": r[3], "created_at": r[4]}
            for r in rows
        ]
    finally:
        conn.close()


def delete_user(user_id: int) -> bool:
    conn = tc_db.get_connection()
    try:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def authenticate_user(email: str, password: str) -> Optional[dict]:
    clean_email = (email or "").strip().lower()
    if not clean_email or not password:
        return None
    conn = tc_db.get_connection()
    try:
        ensure_default_admin()
        row = conn.execute(
            "SELECT id, email, password_hash, role, workspace_id FROM users WHERE email = ?",
            (clean_email,),
        ).fetchone()
        if not row or not verify_password(password, row[2]):
            return None
        return {"id": row[0], "email": row[1], "role": row[3], "workspace_id": row[4]}
    finally:
        conn.close()


def create_session(user: dict) -> str:
    token = secrets.token_urlsafe(32)
    exp = time.time() + SESSION_TTL_SEC
    conn = tc_db.get_connection()
    try:
        conn.execute(
            "INSERT INTO user_sessions (token, user_id, workspace_id, role, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (token, user["id"], user["workspace_id"], user["role"], exp),
        )
        conn.commit()
        return token
    finally:
        conn.close()


def get_session_user(request: Request) -> Optional[dict]:
    token = (request.cookies.get(session_cookie_name()) or "").strip()
    if not token:
        return None
    conn = tc_db.get_connection()
    try:
        row = conn.execute(
            "SELECT s.user_id, u.email, s.role, s.workspace_id, s.expires_at "
            "FROM user_sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token = ?",
            (token,),
        ).fetchone()
        if not row:
            return None
        if float(row[4]) < time.time():
            conn.execute("DELETE FROM user_sessions WHERE token = ?", (token,))
            conn.commit()
            return None
        return {"id": row[0], "email": row[1], "role": row[2], "workspace_id": row[3]}
    finally:
        conn.close()


def delete_session(token: str) -> None:
    if not token:
        return
    conn = tc_db.get_connection()
    try:
        conn.execute("DELETE FROM user_sessions WHERE token = ?", (token,))
        conn.commit()
    finally:
        conn.close()


def is_admin_authorized(request: Request) -> bool:
    sess = get_session_user(request)
    if sess and sess.get("role") == "superadmin":
        return True
    expected = admin_key_value()
    if not expected:
        return True
    provided = (
        request.headers.get("x-admin-key")
        or request.cookies.get(admin_cookie_name())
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
    sess = get_session_user(request)
    if sess:
        if sess.get("role") == "superadmin":
            override = (request.cookies.get(sandbox_ws_cookie_name()) or "").strip()
            if override in SANDBOX_WORKSPACES:
                return override
        return sess["workspace_id"]
    key = (
        request.headers.get("x-workspace-key")
        or request.cookies.get(ws_cookie_name())
        or ""
    ).strip()
    if not key:
        return None
    return lookup_workspace_by_key(key)
