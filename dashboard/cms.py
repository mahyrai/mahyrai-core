"""Super-User CMS store for workspaces, model registry, and system prompt settings."""
from __future__ import annotations

import time
from typing import Optional

import db as tc_db
from dashboard import auth

DEFAULT_CMS_MODELS = [
    ("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)", "Light, fast, token-saving", "free", 1, 10),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)", "Balanced for coding & debugging", "free", 1, 20),
    ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)", "High effort Gemini Hydrogen", "bronze", 1, 25),
    ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)", "Fast & light", "bronze", 1, 30),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)", "Balanced Carbon", "bronze", 1, 35),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)", "Deeper reasoning", "pro", 1, 40),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)", "Deep reasoning medium", "pro", 1, 45),
    ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)", "Fast Sonnet model", "pro", 1, 50),
    ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)", "Balanced Sonnet model", "pro", 1, 60),
    ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)", "High effort Sonnet", "pro", 1, 65),
    ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)", "Flagship complex reasoning", "enterprise", 1, 70),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)", "Flagship medium", "enterprise", 1, 80),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)", "Flagship max reasoning", "enterprise", 1, 90),
]


def ensure_cms_seeded(conn=None) -> None:
    """Idempotently seed default CMS model registry if empty."""
    own = conn is None
    if own:
        conn = tc_db.get_connection()
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM cms_models").fetchone()[0]
        if cnt == 0:
            conn.executemany(
                "INSERT INTO cms_models (id, label, description, required_tier, enabled, sort_order) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                DEFAULT_CMS_MODELS,
            )
            conn.commit()
    finally:
        if own:
            conn.close()


def list_models(include_disabled: bool = True) -> list[dict]:
    """Return all CMS-configured AI models ordered by sort_order."""
    conn = tc_db.get_connection()
    try:
        ensure_cms_seeded(conn)
        q = "SELECT id, label, description, required_tier, enabled, sort_order FROM cms_models"
        if not include_disabled:
            q += " WHERE enabled = 1"
        q += " ORDER BY sort_order ASC, id ASC"
        rows = conn.execute(q).fetchall()
        return [
            {
                "id": r[0],
                "label": r[1],
                "description": r[2] or "",
                "required_tier": r[3],
                "enabled": bool(r[4]),
                "sort_order": int(r[5] or 0),
            }
            for r in rows
        ]
    finally:
        conn.close()


def update_model(
    model_id: str,
    *,
    label: Optional[str] = None,
    description: Optional[str] = None,
    required_tier: Optional[str] = None,
    enabled: Optional[bool] = None,
) -> Optional[dict]:
    """Update a model entry in cms_models."""
    conn = tc_db.get_connection()
    try:
        ensure_cms_seeded(conn)
        row = conn.execute("SELECT id FROM cms_models WHERE id = ?", (model_id,)).fetchone()
        if not row:
            return None
        updates, params = [], []
        if label is not None:
            updates.append("label = ?")
            params.append(label.strip())
        if description is not None:
            updates.append("description = ?")
            params.append(description.strip())
        if required_tier is not None:
            if required_tier not in ("free", "bronze", "pro", "enterprise"):
                raise ValueError(f"Invalid tier: {required_tier}")
            updates.append("required_tier = ?")
            params.append(required_tier)
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)
        if updates:
            params.append(model_id)
            conn.execute(f"UPDATE cms_models SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
    finally:
        conn.close()
    for m in list_models(include_disabled=True):
        if m["id"] == model_id:
            return m
    return None


def get_setting(key: str, default: str = "") -> str:
    conn = tc_db.get_connection()
    try:
        row = conn.execute("SELECT value FROM cms_settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default
    finally:
        conn.close()


def set_setting(key: str, value: Optional[str]) -> str:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn = tc_db.get_connection()
    try:
        if value is None or not str(value).strip():
            conn.execute("DELETE FROM cms_settings WHERE key = ?", (key,))
            conn.commit()
            return ""
        conn.execute(
            "INSERT INTO cms_settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, str(value), now),
        )
        conn.commit()
        return str(value)
    finally:
        conn.close()


def get_system_prompt(default_prompt: str) -> str:
    """Return CMS-customized system prompt if set, else default_prompt."""
    val = get_setting("system_prompt", "")
    return val.strip() if val.strip() else default_prompt


def list_workspaces_with_subs() -> list[dict]:
    """List all workspaces joined with their subscription tier & quota."""
    conn = tc_db.get_connection()
    try:
        rows = conn.execute(
            "SELECT w.id, w.name, w.created_at, w.access_key, "
            "COALESCE(s.tier, 'free'), COALESCE(s.tokens_used, 0), COALESCE(s.tokens_limit, 100000) "
            "FROM workspaces w "
            "LEFT JOIN subscriptions s ON s.workspace_id = w.id "
            "ORDER BY CASE WHEN w.id = 'default' THEN 0 ELSE 1 END, w.id ASC"
        ).fetchall()
        missing = [(auth.generate_access_key(), r[0]) for r in rows if not r[3]]
        if missing:
            conn.executemany("UPDATE workspaces SET access_key = ? WHERE id = ?", missing)
            conn.commit()
            key_map = {ws_id: k for k, ws_id in missing}
        else:
            key_map = {}
        return [
            {
                "id": r[0],
                "name": r[1],
                "created_at": r[2],
                "access_key": r[3] or key_map.get(r[0], ""),
                "tier": r[4],
                "tokens_used": int(r[5] or 0),
                "tokens_limit": int(r[6] or 100_000),
            }
            for r in rows
        ]
    finally:
        conn.close()


def upsert_workspace(
    ws_id: str,
    *,
    name: Optional[str] = None,
    tier: Optional[str] = None,
    tokens_limit: Optional[int] = None,
    reset_usage: bool = False,
    rotate_key: bool = False,
) -> dict:
    """Create or update a workspace and its subscription tier/quota."""
    clean_id = ws_id.strip()
    if not clean_id:
        raise ValueError("Workspace ID is required")
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    default_limits = {"free": 250_000, "bronze": 2_000_000, "pro": 10_000_000, "enterprise": 50_000_000}
    if tier is not None and tier not in default_limits:
        raise ValueError(f"Invalid tier: {tier}")

    conn = tc_db.get_connection()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO workspaces (id, name, access_key, created_at) VALUES (?, ?, ?, ?)",
            (clean_id, name or clean_id, auth.generate_access_key(), now),
        )
        if name is not None:
            conn.execute("UPDATE workspaces SET name = ? WHERE id = ?", (name.strip() or clean_id, clean_id))
        if rotate_key:
            conn.execute("UPDATE workspaces SET access_key = ? WHERE id = ?", (auth.generate_access_key(), clean_id))

        sub = conn.execute(
            "SELECT tier, tokens_used, tokens_limit FROM subscriptions WHERE workspace_id = ?",
            (clean_id,),
        ).fetchone()
        cur_tier = tier or (sub[0] if sub else "free")
        cur_used = 0 if reset_usage else (int(sub[1]) if sub else 0)
        cur_limit = int(tokens_limit) if tokens_limit is not None else (
            default_limits[cur_tier] if tier is not None else (int(sub[2]) if sub else default_limits[cur_tier])
        )
        conn.execute(
            "INSERT INTO subscriptions (workspace_id, tier, tokens_used, tokens_limit, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(workspace_id) DO UPDATE SET "
            "tier = excluded.tier, tokens_used = excluded.tokens_used, "
            "tokens_limit = excluded.tokens_limit, updated_at = excluded.updated_at",
            (clean_id, cur_tier, cur_used, cur_limit, now),
        )
        conn.commit()
    finally:
        conn.close()

    for w in list_workspaces_with_subs():
        if w["id"] == clean_id:
            return w
    return {"id": clean_id, "name": name or clean_id, "tier": cur_tier, "tokens_used": cur_used, "tokens_limit": cur_limit}
