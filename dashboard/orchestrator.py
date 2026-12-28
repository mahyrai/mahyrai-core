"""Tier-aware Task Orchestrator & Role-based Model Router."""
from __future__ import annotations

import json
import re
from typing import Optional

from dashboard import cms, subscription

DEFAULT_ROLE_ROUTES: dict[str, str] = {
    "explorer": "gemini-4-hydrogen-low",
    "runner": "gemini-4-hydrogen-low",
    "coder": "gemini-4-carbon-medium",
    "debugger": "claude-sonnet-5-5-medium",
}

OPENROUTER_DEFAULT_ROLE_ROUTES: dict[str, str] = {
    "explorer": "google/gemini-2.5-flash-lite",
    "runner": "google/gemini-2.5-flash-lite",
    "coder": "qwen/qwen3-coder-next",
    "debugger": "anthropic/claude-sonnet-4.6",
}

ROLE_FALLBACK_ORDER = [
    "claude-opus-5-5-high",
    "claude-opus-5-5-medium",
    "claude-opus-5-5-low",
    "claude-sonnet-5-5-high",
    "claude-sonnet-5-5-medium",
    "claude-sonnet-5-5-low",
    "gemini-4-neon-medium",
    "gemini-4-neon-low",
    "gemini-4-carbon-medium",
    "gemini-4-carbon-low",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-low",
]

OPENROUTER_FALLBACK_ORDER = [
    "anthropic/claude-sonnet-4.6",
    "google/gemini-2.5-pro-preview",
    "qwen/qwen3-coder-next",
    "google/gemini-3.1-flash-lite",
    "google/gemini-2.5-flash-lite",
]


def _route_config() -> tuple[str, dict[str, str], list[str], str]:
    if cms.active_ai_provider() == "openrouter":
        return (
            "role_routes_openrouter",
            OPENROUTER_DEFAULT_ROLE_ROUTES,
            OPENROUTER_FALLBACK_ORDER,
            "google/gemini-2.5-flash-lite",
        )
    return (
        "role_routes",
        DEFAULT_ROLE_ROUTES,
        ROLE_FALLBACK_ORDER,
        "gemini-4-hydrogen-low",
    )


def get_role_routes() -> dict[str, str]:
    """Read role -> model routing table from CMS settings (or provider defaults)."""
    setting_key, defaults, _, _ = _route_config()
    raw = cms.get_setting(setting_key, "")
    routes = dict(defaults)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if k in routes and isinstance(v, str) and v.strip():
                        routes[k] = v.strip()
        except json.JSONDecodeError:
            pass
    return routes


def set_role_routes(routes: dict[str, str]) -> dict[str, str]:
    """Persist role -> model routing table in CMS settings for the active provider."""
    setting_key, defaults, _, _ = _route_config()
    merged = dict(defaults)
    for k, v in (routes or {}).items():
        if k in merged and isinstance(v, str) and v.strip():
            merged[k] = v.strip()
    cms.set_setting(setting_key, json.dumps(merged, indent=2))
    return merged


def resolve_model_for_role(role: str, workspace_id: str) -> tuple[str, bool]:
    """Pick the configured model for `role`, clamped to what `workspace_id`'s tier allows.

    Returns (model_id, was_clamped).
    """
    _, defaults, fallback_order, ultimate_fallback = _route_config()
    routes = get_role_routes()
    preferred = routes.get(role, defaults["explorer"])
    ok, _, _ = subscription.check_tier_access(workspace_id, preferred, "low")
    if ok:
        return preferred, False

    sub = subscription.get_subscription(workspace_id)
    allowed = set(sub.get("allowed_models") or [])
    # Pick strongest allowed model from fallback_order starting below preferred
    start_idx = fallback_order.index(preferred) + 1 if preferred in fallback_order else 0
    for candidate in fallback_order[start_idx:]:
        if candidate in allowed:
            return candidate, True
    for candidate in reversed(fallback_order):
        if candidate in allowed:
            return candidate, True
    return ultimate_fallback, True


def classify_and_slice(prompt: str) -> tuple[str, list[dict]]:
    """Decide whether a prompt needs single-agent fast path or orchestrated slices (0 LLM tokens)."""
    text = (prompt or "").strip()
    low = text.lower()

    # Multi-domain / multi-step detection
    domains = []
    if re.search(r"\b(web|playwright|ui|browser|login)\b", low):
        domains.append("web")
    if re.search(r"\b(api|endpoint|rest|http)\b", low):
        domains.append("api")
    if re.search(r"\b(db|database|sql|sqlite)\b", low):
        domains.append("db")

    numbered = re.findall(r"(?:^|\n)\s*(?:\d+[\.\)]|-)\s+\S+", text)
    is_debug = bool(re.search(r"\b(debug|troubleshoot|root cause|fix|error|fail|crash|stuck|perbaiki|benerin|kenapa\s+gagal)\b", low))
    is_run = bool(re.search(r"\b(run|execute|pytest|report|test suite|jalankan|eksekusi)\b", low))

    if len(domains) >= 2 or len(numbered) >= 3:
        slices = [{"role": "explorer", "task": f"Inspect target context & existing helpers for: {text[:160]}"}]
        if len(domains) >= 2:
            for d in domains:
                slices.append({"role": "coder", "task": f"Implement/update {d.upper()} test coverage per requirements."})
        else:
            slices.append({"role": "coder", "task": "Implement requested changes across modules."})
        if is_run or domains:
            slices.append({"role": "runner", "task": "Run tests via sh run_tc.sh / pytest and summarize report."})
        return "orchestrated", slices

    if is_debug:
        return "single", [{"role": "debugger", "task": text}]
    if re.search(r"\b(create|write|add|build|edit|update|refactor|generate|tulis|buat|buatkan|susun|implement|script|skrip|fase\s*3|automation|otomatisasi|daftarkan|daftar|draft|register|approve|lanjutkan|lanjut|continue)\b", low):
        return "single", [{"role": "coder", "task": text}]
    if is_run:
        return "single", [{"role": "runner", "task": text}]
    return "single", [{"role": "explorer", "task": text}]


def build_route_plan(prompt: str, workspace_id: str) -> dict:
    """Build full tier-aware routing plan (mode, slices with resolved models, primary model)."""
    mode, raw_slices = classify_and_slice(prompt)
    resolved_slices = []
    for s in raw_slices:
        model, clamped = resolve_model_for_role(s["role"], workspace_id)
        resolved_slices.append({
            "role": s["role"],
            "task": s["task"],
            "model": model,
            "clamped": clamped,
        })
    # Primary model for agy execution (strongest role in plan, clamped to tier)
    primary_role = "debugger" if any(s["role"] == "debugger" for s in resolved_slices) else (
        "coder" if any(s["role"] == "coder" for s in resolved_slices) else resolved_slices[0]["role"]
    )
    primary_model, primary_clamped = resolve_model_for_role(primary_role, workspace_id)
    return {
        "mode": mode,
        "workspace_id": workspace_id,
        "primary_role": primary_role,
        "primary_model": primary_model,
        "clamped": primary_clamped,
        "slices": resolved_slices,
    }


def get_effective_matrix() -> list[dict]:
    """Compute effective role -> model mapping for every subscription tier (for /admin CMS)."""
    _, defaults, fallback_order, ultimate_fallback = _route_config()
    routes = get_role_routes()
    cms_models = {m["id"]: m for m in cms.list_models(include_disabled=False)}
    rows = []
    for tier in subscription.TIER_ORDER:
        tier_rank = subscription.TIER_RANK[tier]
        allowed = {
            mid for mid, m in cms_models.items()
            if subscription.TIER_RANK.get(m["required_tier"], 3) <= tier_rank
        }
        resolved = {}
        for role in ("explorer", "runner", "coder", "debugger"):
            pref = routes.get(role, defaults["explorer"])
            if pref in allowed:
                resolved[role] = {"model": pref, "clamped": False}
            else:
                picked = ultimate_fallback
                start_idx = fallback_order.index(pref) + 1 if pref in fallback_order else 0
                for cand in fallback_order[start_idx:]:
                    if cand in allowed:
                        picked = cand
                        break
                else:
                    for cand in reversed(fallback_order):
                        if cand in allowed:
                            picked = cand
                            break
                resolved[role] = {"model": picked, "clamped": True}
        rows.append({"tier": tier, "label": subscription.TIER_POLICIES[tier]["label"], "roles": resolved})
    return rows
