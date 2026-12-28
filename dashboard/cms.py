"""Super-User CMS store for workspaces, model registry, and system prompt settings."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Optional

import db as tc_db
from dashboard import auth


def active_ai_provider() -> str:
    """Resolve active LLM provider ('openrouter' or 'agy') without circular imports."""
    raw = os.getenv("MAHYRAI_AI_PROVIDER", "auto").strip().lower()
    if raw == "openrouter":
        return "openrouter"
    if raw == "agy":
        return "agy"
    return "openrouter" if os.getenv("OPENROUTER_API_KEY", "").strip() else "agy"


OPENROUTER_CMS_MODELS = [
    ("google/gemini-2.5-flash-lite", "Fast", "Ultra-fast exploration & quick drafts", "free", 1, 10, "google/gemini-2.5-flash-lite"),
    ("google/gemini-3.1-flash-lite", "Balanced", "Fast & crisp QA reasoning", "bronze", 1, 20, "google/gemini-3.1-flash-lite"),
    ("qwen/qwen3-coder-next", "Coder", "Best for QA script generation & fixes", "bronze", 1, 30, "qwen/qwen3-coder-next"),
    ("google/gemini-2.5-pro-preview", "Reasoning", "Deep reasoning for complex flows", "pro", 1, 40, "google/gemini-2.5-pro-preview"),
    ("anthropic/claude-sonnet-4.6", "Flagship", "Maximum accuracy & complex debugging", "pro", 1, 50, "anthropic/claude-sonnet-4.6"),
    ("anthropic/claude-opus-4.6", "Ultra", "Top-tier flagship intelligence (higher credit usage)", "enterprise", 1, 60, "anthropic/claude-opus-4.6"),
]

_LEGACY_OPENROUTER_LABELS = {
    "google/gemini-2.5-flash-lite": ("Gemini 2.5 Flash Lite", "Fast", "Ultra-fast exploration & quick drafts"),
    "google/gemini-3.1-flash-lite": ("Gemini 3.1 Flash Lite", "Balanced", "Fast & crisp QA reasoning"),
    "qwen/qwen3-coder-next": ("Qwen3 Coder Next", "Coder", "Best for QA script generation & fixes"),
    "google/gemini-2.5-pro-preview": ("Gemini 2.5 Pro", "Reasoning", "Deep reasoning for complex flows"),
    "anthropic/claude-sonnet-4.6": ("Claude Sonnet 4.6", "Flagship", "Maximum accuracy & complex debugging"),
}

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
    """Idempotently seed default AGY & OpenRouter CMS model registries."""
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
        cur = conn.executemany(
            "INSERT OR IGNORE INTO cms_models "
            "(id, label, description, required_tier, enabled, sort_order, provider_model_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            OPENROUTER_CMS_MODELS,
        )
        changed = bool(cur.rowcount)
        bf = conn.execute(
            "UPDATE cms_models SET provider_model_id = id "
            "WHERE id LIKE '%/%' AND COALESCE(provider_model_id, '') = ''"
        )
        changed = changed or bool(bf.rowcount)
        for mid, (old_lbl, new_lbl, new_desc) in _LEGACY_OPENROUTER_LABELS.items():
            upd = conn.execute(
                "UPDATE cms_models SET label = ?, description = ? WHERE id = ? AND label = ?",
                (new_lbl, new_desc, mid, old_lbl),
            )
            changed = changed or bool(upd.rowcount)
        if changed:
            conn.commit()
    finally:
        if own:
            conn.close()


def list_models(include_disabled: bool = True, provider: Optional[str] = None) -> list[dict]:
    """Return CMS-configured AI models filtered by active provider ('openrouter', 'agy', or 'all')."""
    prov = (provider or active_ai_provider()).strip().lower()
    conn = tc_db.get_connection()
    try:
        ensure_cms_seeded(conn)
        q = "SELECT id, label, description, required_tier, enabled, sort_order, provider_model_id FROM cms_models"
        if not include_disabled:
            q += " WHERE enabled = 1"
        q += " ORDER BY sort_order ASC, id ASC"
        rows = conn.execute(q).fetchall()
        out = [
            {
                "id": r[0],
                "label": r[1],
                "description": r[2] or "",
                "required_tier": r[3],
                "enabled": bool(r[4]),
                "sort_order": int(r[5] or 0),
                "provider_model_id": r[6] or "",
            }
            for r in rows
        ]
        if prov == "openrouter":
            return [m for m in out if "/" in m["id"]]
        if prov == "agy":
            return [m for m in out if "/" not in m["id"]]
        return out
    finally:
        conn.close()


def resolve_provider_model_id(model_ref: str) -> str:
    """Resolve live CMS provider_model_id by model ID or role label (case-insensitive)."""
    ref = (model_ref or "").strip()
    if not ref:
        return ""
    conn = tc_db.get_connection()
    try:
        ensure_cms_seeded(conn)
        row = conn.execute(
            "SELECT provider_model_id FROM cms_models WHERE id = ? OR LOWER(label) = LOWER(?) LIMIT 1",
            (ref, ref),
        ).fetchone()
        return (row[0] or "").strip() if row else ""
    finally:
        conn.close()


def update_model(
    model_id: str,
    *,
    label: Optional[str] = None,
    description: Optional[str] = None,
    required_tier: Optional[str] = None,
    enabled: Optional[bool] = None,
    provider_model_id: Optional[str] = None,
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
        if provider_model_id is not None:
            updates.append("provider_model_id = ?")
            params.append(provider_model_id.strip())
        if updates:
            params.append(model_id)
            conn.execute(f"UPDATE cms_models SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
    finally:
        conn.close()
    for m in list_models(include_disabled=True, provider="all"):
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


DEFAULT_REPORTING_POLICY: dict[str, dict[str, bool]] = {
    "free": {"log": True, "screenshot": False, "video": False},
    "bronze": {"log": True, "screenshot": True, "video": False},
    "pro": {"log": True, "screenshot": True, "video": True},
    "enterprise": {"log": True, "screenshot": True, "video": True},
}


def _normalize_reporting_policy(raw: Optional[dict]) -> dict[str, dict[str, bool]]:
    out = {t: dict(flags) for t, flags in DEFAULT_REPORTING_POLICY.items()}
    if not isinstance(raw, dict):
        return out
    for tier, flags in raw.items():
        if tier in out and isinstance(flags, dict):
            for key in ("log", "screenshot", "video"):
                if key in flags:
                    # Base package features (True in DEFAULT) cannot be unchecked
                    out[tier][key] = DEFAULT_REPORTING_POLICY[tier][key] or bool(flags[key])
    return out


def get_reporting_policy() -> dict[str, dict[str, bool]]:
    """Return per-tier reporting capabilities (log, screenshot, video)."""
    raw_txt = get_setting("reporting_policy", "")
    if not raw_txt:
        return _normalize_reporting_policy(None)
    try:
        return _normalize_reporting_policy(json.loads(raw_txt))
    except Exception:
        return _normalize_reporting_policy(None)


def set_reporting_policy(policy: dict) -> dict[str, dict[str, bool]]:
    """Persist per-tier reporting toggles to cms_settings."""
    normalized = _normalize_reporting_policy(policy)
    set_setting("reporting_policy", json.dumps(normalized))
    return normalized


def get_workspace_reporting_policy(workspace_id: Optional[str] = None) -> dict:
    """Resolve effective reporting policy for a workspace's subscription tier."""
    ws = workspace_id or tc_db.resolve_workspace()
    conn = tc_db.get_connection()
    try:
        row = conn.execute(
            "SELECT tier FROM subscriptions WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        tier = row[0] if row and row[0] in DEFAULT_REPORTING_POLICY else "free"
    finally:
        conn.close()
    policy = get_reporting_policy()[tier]
    return {"tier": tier, **policy}


DEFAULT_TIER_ENTITLEMENTS: dict[str, dict] = {
    "free": {
        "platform_web": True,
        "platform_api": False,
        "platform_db": False,
        "platform_mobile": False,
        "troubleshoot_ai": False,
        "smart_orchestrator": False,
        "media_upload": False,
        "editable_test_vars": False,
        "email_report": False,
        "api_key_access": False,
        "max_users": 1,
        "max_tcs": 10,
    },
    "bronze": {
        "platform_web": True,
        "platform_api": True,
        "platform_db": False,
        "platform_mobile": False,
        "troubleshoot_ai": True,
        "smart_orchestrator": False,
        "media_upload": True,
        "editable_test_vars": True,
        "email_report": True,
        "api_key_access": False,
        "max_users": 5,
        "max_tcs": 50,
    },
    "pro": {
        "platform_web": True,
        "platform_api": True,
        "platform_db": True,
        "platform_mobile": False,
        "troubleshoot_ai": True,
        "smart_orchestrator": True,
        "media_upload": True,
        "editable_test_vars": True,
        "email_report": True,
        "api_key_access": True,
        "max_users": 15,
        "max_tcs": 250,
    },
    "enterprise": {
        "platform_web": True,
        "platform_api": True,
        "platform_db": True,
        "platform_mobile": True,
        "troubleshoot_ai": True,
        "smart_orchestrator": True,
        "media_upload": True,
        "editable_test_vars": True,
        "email_report": True,
        "api_key_access": True,
        "max_users": 0,
        "max_tcs": 0,
    },
}

_ENT_BOOL_KEYS = (
    "platform_web",
    "platform_api",
    "platform_db",
    "platform_mobile",
    "troubleshoot_ai",
    "smart_orchestrator",
    "media_upload",
    "editable_test_vars",
    "email_report",
    "api_key_access",
)
_ENT_INT_KEYS = ("max_users", "max_tcs")


def _normalize_tier_entitlements(raw: Optional[dict]) -> dict[str, dict]:
    out = {t: dict(cfg) for t, cfg in DEFAULT_TIER_ENTITLEMENTS.items()}
    if not isinstance(raw, dict):
        return out
    for tier, cfg in raw.items():
        if tier not in out or not isinstance(cfg, dict):
            continue
        for k in _ENT_BOOL_KEYS:
            if k in cfg:
                # Base package features (True in DEFAULT) cannot be unchecked
                out[tier][k] = bool(DEFAULT_TIER_ENTITLEMENTS[tier][k]) or bool(cfg[k])
        for k in _ENT_INT_KEYS:
            if k in cfg and cfg[k] is not None:
                try:
                    out[tier][k] = max(0, int(cfg[k]))
                except (TypeError, ValueError):
                    pass
    return out


def get_tier_entitlements() -> dict[str, dict]:
    """Return per-tier feature toggles and numeric limits."""
    raw_txt = get_setting("tier_entitlements", "")
    if not raw_txt:
        return _normalize_tier_entitlements(None)
    try:
        return _normalize_tier_entitlements(json.loads(raw_txt))
    except Exception:
        return _normalize_tier_entitlements(None)


def set_tier_entitlements(raw: dict) -> dict[str, dict]:
    """Persist per-tier feature entitlements to cms_settings."""
    normalized = _normalize_tier_entitlements(raw)
    set_setting("tier_entitlements", json.dumps(normalized))
    return normalized


def get_workspace_entitlements(workspace_id: Optional[str] = None) -> dict:
    """Resolve effective feature entitlements for a workspace's tier."""
    ws = workspace_id or tc_db.resolve_workspace()
    conn = tc_db.get_connection()
    try:
        row = conn.execute(
            "SELECT tier FROM subscriptions WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        tier = row[0] if row and row[0] in DEFAULT_TIER_ENTITLEMENTS else "free"
    finally:
        conn.close()
    return {"tier": tier, **get_tier_entitlements()[tier]}


def check_workspace_entitlement(workspace_id: Optional[str], feature: str) -> tuple[bool, str]:
    """Return (allowed, error_detail) for a boolean entitlement feature."""
    ent = get_workspace_entitlements(workspace_id)
    if ent.get(feature, True):
        return True, ""
    label = feature.replace("_", " ").title()
    return False, f"Feature '{label}' is not enabled for {ent['tier'].capitalize()} tier."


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
        exists = conn.execute("SELECT 1 FROM workspaces WHERE id = ?", (clean_id,)).fetchone()
        if not exists:
            auth.validate_workspace_id(clean_id)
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


DEFAULT_RETENTION_DAYS: dict[str, int] = {
    "free": 7,
    "bronze": 30,
    "pro": 90,
    "enterprise": 90,
}


def _normalize_retention_policy(raw: Optional[dict]) -> dict[str, int]:
    out = dict(DEFAULT_RETENTION_DAYS)
    if not isinstance(raw, dict):
        return out
    for tier, val in raw.items():
        if tier in out and val is not None:
            try:
                out[tier] = max(1, min(int(val), 3650))
            except (TypeError, ValueError):
                pass
    return out


def get_retention_policy() -> dict[str, int]:
    """Return evidence/run retention days per tier."""
    raw_txt = get_setting("retention_policy", "")
    if not raw_txt:
        return dict(DEFAULT_RETENTION_DAYS)
    try:
        return _normalize_retention_policy(json.loads(raw_txt))
    except Exception:
        return dict(DEFAULT_RETENTION_DAYS)


def set_retention_policy(raw: dict) -> dict[str, int]:
    """Persist evidence/run retention days per tier."""
    normalized = _normalize_retention_policy(raw)
    set_setting("retention_policy", json.dumps(normalized))
    return normalized


def get_workspace_retention_days(workspace_id: Optional[str] = None) -> int:
    """Return retention days for the given (or active) workspace."""
    ws = workspace_id or tc_db.resolve_workspace()
    conn = tc_db.get_connection()
    try:
        row = conn.execute(
            "SELECT tier FROM subscriptions WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
    finally:
        conn.close()
    tier = (row[0] if row else "free") or "free"
    policy = get_retention_policy()
    return int(policy.get(tier, DEFAULT_RETENTION_DAYS["free"]))


def purge_expired_runs(runs_dir: Path, max_age_by_ws: Optional[dict[str, int]] = None) -> int:
    """Delete run directories older than their workspace's retention policy.

    Returns the number of purged run directories.
    """
    import shutil

    if not runs_dir.is_dir():
        return 0
    now = time.time()
    cache: dict[str, int] = dict(max_age_by_ws or {})
    purged = 0
    for d in runs_dir.iterdir():
        if not d.is_dir():
            continue
        meta_file = d / "meta.json"
        ws = "default"
        ref_ts = d.stat().st_mtime
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text())
                if isinstance(meta, dict):
                    ws = meta.get("workspace_id", "default") or "default"
            except Exception:
                pass
            ref_ts = meta_file.stat().st_mtime
        if ws not in cache:
            cache[ws] = get_workspace_retention_days(ws)
        max_age_sec = max(1, int(cache[ws])) * 86400
        if now - ref_ts > max_age_sec:
            shutil.rmtree(d, ignore_errors=True)
            purged += 1
    return purged

