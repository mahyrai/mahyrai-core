"""Subscription tier & token quota guard for Mahyra AI Harness."""
from __future__ import annotations

import time
from typing import Optional

import db as tc_db
from dashboard import cms

TIER_ORDER = ("free", "bronze", "pro", "enterprise")
TIER_RANK = {"free": 0, "bronze": 1, "pro": 2, "enterprise": 3}

FREE_MODELS = {
    None,
    "",
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "google/gemini-2.5-flash-lite",
}

BRONZE_MODELS = FREE_MODELS | {
    "gemini-4-hydrogen-high",
    "gemini-4-carbon-low",
    "gemini-4-carbon-medium",
    "google/gemini-3.1-flash-lite",
    "qwen/qwen3-coder-next",
}

PRO_MODELS = BRONZE_MODELS | {
    "gemini-4-neon-low",
    "gemini-4-neon-medium",
    "claude-sonnet-5-5-low",
    "claude-sonnet-5-5-medium",
    "claude-sonnet-5-5-high",
    "google/gemini-2.5-pro-preview",
    "anthropic/claude-sonnet-4.6",
}

ENTERPRISE_MODELS = PRO_MODELS | {
    "claude-opus-5-5-low",
    "claude-opus-5-5-medium",
    "claude-opus-5-5-high",
}

TIER_POLICIES = {
    "free": {
        "label": "Free",
        "tokens_limit": 250_000,
        "allowed_models": FREE_MODELS,
        "allowed_efforts": {None, "", "low", "medium"},
    },
    "bronze": {
        "label": "Bronze",
        "tokens_limit": 2_000_000,
        "allowed_models": BRONZE_MODELS,
        "allowed_efforts": {None, "", "low", "medium", "high"},
    },
    "pro": {
        "label": "Pro",
        "tokens_limit": 10_000_000,
        "allowed_models": PRO_MODELS,
        "allowed_efforts": {None, "", "low", "medium", "high"},
    },
    "enterprise": {
        "label": "Enterprise",
        "tokens_limit": 50_000_000,
        "allowed_models": ENTERPRISE_MODELS,
        "allowed_efforts": {None, "", "low", "medium", "high"},
    },
}


def required_tier_for_model(model: Optional[str]) -> str:
    """Return minimum tier required for a given model ID."""
    if model in FREE_MODELS:
        return "free"
    if model in BRONZE_MODELS:
        return "bronze"
    if model in PRO_MODELS:
        return "pro"
    return "enterprise"


def get_subscription(workspace_id: Optional[str] = None) -> dict:
    """Fetch (or auto-initialize) the workspace subscription record."""
    ws = workspace_id or tc_db.resolve_workspace()
    conn = tc_db.get_connection()
    try:
        row = conn.execute(
            "SELECT workspace_id, tier, tokens_used, tokens_limit, updated_at "
            "FROM subscriptions WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        if not row:
            now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            limit = TIER_POLICIES["free"]["tokens_limit"]
            conn.execute(
                "INSERT INTO subscriptions (workspace_id, tier, tokens_used, tokens_limit, updated_at) "
                "VALUES (?, 'free', 0, ?, ?)",
                (ws, limit, now),
            )
            conn.commit()
            row = (ws, "free", 0, limit, now)
    finally:
        conn.close()

    tier = row[1] if row[1] in TIER_POLICIES else "free"
    policy = TIER_POLICIES[tier]
    cms_models = cms.list_models(include_disabled=False)
    allowed_models = sorted(
        m["id"] for m in cms_models
        if TIER_RANK.get(m["required_tier"], 2) <= TIER_RANK[tier]
    )
    return {
        "workspace_id": row[0],
        "tier": tier,
        "label": policy["label"],
        "tokens_used": int(row[2] or 0),
        "tokens_limit": int(row[3] or policy["tokens_limit"]),
        "allowed_models": allowed_models,
        "allowed_efforts": sorted(e for e in policy["allowed_efforts"] if e),
        "models": cms_models,
        "ai_provider": cms.active_ai_provider(),
        "updated_at": row[4],
    }


def set_workspace_tier(workspace_id: str, tier: str, reset_usage: bool = False) -> dict:
    """Update workspace subscription tier (and token limit)."""
    if tier not in TIER_POLICIES:
        raise ValueError(f"Unknown tier: {tier}")
    sub = get_subscription(workspace_id)
    limit = TIER_POLICIES[tier]["tokens_limit"]
    used = 0 if reset_usage else sub["tokens_used"]
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn = tc_db.get_connection()
    try:
        conn.execute(
            "UPDATE subscriptions SET tier = ?, tokens_limit = ?, tokens_used = ?, updated_at = ? "
            "WHERE workspace_id = ?",
            (tier, limit, used, now, workspace_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_subscription(workspace_id)


def check_tier_access(
    workspace_id: str,
    model: Optional[str],
    effort: Optional[str] = None,
) -> tuple[bool, int, str]:
    """Validate whether workspace tier & quota allow the requested model/effort.

    Returns (allowed, http_status, detail_message).
    """
    sub = get_subscription(workspace_id)
    policy = TIER_POLICIES[sub["tier"]]

    if sub["tokens_used"] >= sub["tokens_limit"]:
        return (
            False,
            429,
            f"Token quota exceeded for {policy['label']} tier "
            f"({sub['tokens_used']:,} / {sub['tokens_limit']:,} tokens). Upgrade tier to continue.",
        )

    norm_model = model or None
    if norm_model is not None:
        all_cms = {m["id"]: m for m in cms.list_models(include_disabled=True)}
        if norm_model in all_cms:
            cm = all_cms[norm_model]
            if not cm["enabled"]:
                return False, 403, f"Model '{norm_model}' is currently disabled by Super-User CMS."
            if TIER_RANK.get(cm["required_tier"], 2) > TIER_RANK[sub["tier"]]:
                return (
                    False,
                    403,
                    f"Model '{norm_model}' requires {cm['required_tier'].capitalize()} tier (current tier: {policy['label']}).",
                )
        elif norm_model not in policy["allowed_models"]:
            req_tier = required_tier_for_model(norm_model).capitalize()
            return (
                False,
                403,
                f"Model '{norm_model}' requires {req_tier} tier (current tier: {policy['label']}).",
            )

    norm_effort = effort or None
    if norm_effort not in policy["allowed_efforts"]:
        return (
            False,
            403,
            f"Effort '{norm_effort}' requires Pro tier or higher (current tier: {policy['label']}).",
        )

    return True, 200, ""


def record_token_usage(workspace_id: str, tokens: int) -> dict:
    """Increment tokens_used for the workspace after an AI turn."""
    delta = max(0, int(tokens or 0))
    sub = get_subscription(workspace_id)
    if delta == 0:
        return sub
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn = tc_db.get_connection()
    try:
        conn.execute(
            "UPDATE subscriptions SET tokens_used = tokens_used + ?, updated_at = ? "
            "WHERE workspace_id = ?",
            (delta, now, workspace_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_subscription(workspace_id)
