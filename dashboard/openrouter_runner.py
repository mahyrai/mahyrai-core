"""Zero-dependency OpenRouter tool-calling agent runner for Mahyra AI Harness."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from qa_harness.isolation import build_workspace_env
from qa_harness.page_inspector import validate_public_url
from qa_harness.scope_guard import check_tool_action
import secrets_crypto

OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
OPENROUTER_DATA_COLLECTION = os.getenv("OPENROUTER_DATA_COLLECTION", "deny").strip().lower() or "deny"
MAX_TOOL_OUTPUT_CHARS = 12_000
MAX_HISTORY_MESSAGES = 60

_OPENROUTER_ACTION_RULES = (
    "\n\n[Execution Rules — 2-Stage QA Flow]\n"
    "- LANGUAGE MATCHING (MANDATORY): ALWAYS reply in the exact language of the user's latest message. "
    "If the user writes in Bahasa Indonesia, write your ENTIRE reply (headings, explanations, table headers/cells, and follow-up prompts) in natural Bahasa Indonesia — NEVER default to English just because these system rules are in English. "
    "If the user writes in English, reply in English.\n"
    "- STRICT QA-ONLY SCOPE: You are exclusively a QA Automation Engineer (Web/API/DB/Mobile). "
    "Asking for recommendations of public dummy/demo websites to practice/test automation "
    "(e.g. 'carikan website dummy buat test automation' — in Indonesian 'buat' means 'for', NOT 'build') IS IN-SCOPE QA: "
    "recommend real public QA demo sites (SauceDemo, Demoblaze, The-Internet, Reqres, Restful-Booker) and ask which site they want to test. "
    "ONLY if the user genuinely asks you to build/create/develop a web app, mobile app, backend/API, landing page, "
    "or any non-QA software (e.g. 'create web apps fintech'), REFUSE politely in 2-3 sentences "
    "WITHOUT calling any file or shell tools, state your QA-only scope (exploring target apps, "
    "drafting/registering TCs, writing & running Web/API/Mobile/DB test scripts, troubleshooting failures), "
    "and ask for the target URL, API endpoint, or public demo site to test instead.\n"
    "- PROPOSAL FIRST (Stage 1): When the user provides a target URL to analyze or test, FIRST call `inspect_page(url)` "
    "to inspect the live DOM, detect redirects (e.g. retired domains redirecting elsewhere), and observe real inputs/buttons/cookie banners — NEVER guess outdated features from memory. "
    "When the user names a target site/URL or asks for possible test cases / scenario ideas "
    "WITHOUT explicitly asking to register immediately, DO NOT call `draft_test_cases` yet. "
    "Present a comprehensive, well-grouped table of possible test cases (typically 6-12 positive, negative, and edge scenarios with code, title, priority, and tags) based on what actually exists on the page, "
    "and end by asking the user to click Approve, Revise, or Reject (the chatbox UI automatically renders clickable buttons for this). "
    "Do NOT claim TCs are already registered in the DB before calling `draft_test_cases`.\n"
    "- REGISTER DRAFTS (Stage 2): As soon as the user clicks 'Approve & Register Draft', explicitly asks to create/register drafts, "
    "or replies with a short confirmation right after a proposal table (e.g. 'ok', 'oke', 'ya', 'setuju', 'gas', 'lanjut', 'daftarkan'), "
    "IMMEDIATELY call the `draft_test_cases` tool in that turn without asking redundant confirmations. "
    "Never print raw JSON drafts instead of calling `draft_test_cases`. "
    "After `draft_test_cases` succeeds, STOP immediately and instruct the user to click Approve on the Draft TCs in the `SCENARIO` panel. "
    "NEVER call `run_test` or try to self-approve (`qa_harness.tc_cli approve`) on unapproved Draft TCs.\n"
    "- LIVE DB TRUTH: Always trust `[Active Workspace Context]` as the live source of truth over earlier chat turns. "
    "If the user says they rejected/deleted drafts (or `[Active Workspace Context]` shows none/fewer), NEVER claim those drafts are still registered or cannot be re-drafted — cleanly propose or re-draft as requested.\n"
    "- ZERO WASTED CALLS: `write_file` automatically creates parent directories — NEVER call `mkdir`, `ls`, `list_directory` (does not exist), "
    "or `read_file` on a brand-new test file that has not been written yet.\n"
    "- REAL DOM, COOKIE MODALS & CREDENTIALS: When writing or fixing web tests, anticipate/dismiss blocking overlays or cookie consent modals "
    "(e.g. `#ccc-module`, Accept/Close buttons) instead of blind retry loops. "
    "If the target site requires real account credentials not yet provided by the user, STOP retrying and ask the user to supply them via `test_vars` or Workspace Secrets.\n"
    "- ACTION-FIRST `fix` / `perbaiki`: When the user asks to `fix` or `perbaiki` a failing test, NEVER reply with tutorial code snippets or `def test_x(page):` — "
    "immediately read the real workspace test file with `read_file`, apply the fix with `edit_file`, and verify with `run_test` using the zero-arg `sync_playwright()` pattern.\n"
    "- When Draft TCs are already approved in the SCENARIO panel (Fase 3 & 4 / Generate), NEVER use Selenium and NEVER accept a pytest `page` fixture (`pytest-playwright` is NOT installed). "
    "Use this EXACT zero-arg Playwright pattern (auto-records MP4 video and auto-dismisses cookie/popup overlays via `goto_and_wait`):\n"
    "  from playwright.sync_api import sync_playwright\n"
    "  from tests.web_helpers import open_web_page, goto_and_wait\n"
    "  from tests.evidence import snap\n"
    "  def test_example():\n"
    "      with sync_playwright() as p:\n"
    "          with open_web_page(p, 'TC-01') as page:\n"
    "              goto_and_wait(page, 'https://...')\n"
    "              snap(page, 'step_ok')\n"
    "Then immediately call the `run_test` tool with `pytest_path` (e.g. `tests/<ws>/test_login.py` — do NOT use `cd /workspace` or compose raw `sh run_tc.sh` via `run_command`).\n"
    "- NEVER waste turns running `ls`/`find` to search for `result.xml` or `output.log`; read pytest stdout directly from `run_test` and fix failing assertions immediately.\n"
    "- NEVER output code blocks or fake tool calls like `default_api.*` as plain text — ALWAYS invoke the real tools.\n"
    "- PENGINGAT BAHASA: Jika pesan user terakhir dalam Bahasa Indonesia, WAJIB jawab seluruhnya dalam Bahasa Indonesia yang natural."
)

MODEL_MAP: dict[str, str] = {
    "gemini-4-hydrogen-low": "google/gemini-2.5-flash-lite",
    "gemini-4-hydrogen-medium": "google/gemini-2.5-flash-lite",
    "gemini-4-hydrogen-high": "google/gemini-3.1-flash-lite",
    "gemini-4-carbon-low": "qwen/qwen3-coder-next",
    "gemini-4-carbon-medium": "qwen/qwen3-coder-next",
    "gemini-4-neon-low": "google/gemini-2.5-pro-preview",
    "gemini-4-neon-medium": "google/gemini-2.5-pro-preview",
    "claude-sonnet-5-5-low": "anthropic/claude-sonnet-4.6",
    "claude-sonnet-5-5-medium": "anthropic/claude-sonnet-4.6",
    "claude-sonnet-5-5-high": "anthropic/claude-sonnet-4.6",
    "claude-opus-5-5-low": "anthropic/claude-sonnet-4.6",
    "claude-opus-5-5-medium": "anthropic/claude-sonnet-4.6",
    "claude-opus-5-5-high": "anthropic/claude-sonnet-4.6",
    "fast": "google/gemini-2.5-flash-lite",
    "balanced": "google/gemini-3.1-flash-lite",
    "coder": "qwen/qwen3-coder-next",
    "reasoning": "google/gemini-2.5-pro-preview",
    "flagship": "anthropic/claude-sonnet-4.6",
    "ultra": "anthropic/claude-opus-4.6",
}

_FORBIDDEN_NAME_RE = re.compile(r"(?:^|/)(?:\.env(?:\.[^/]+)?|AGENTS\.md|docs(?:/|$))", re.IGNORECASE)
_SAFE_AUTO_CMD_RE = re.compile(
    r"^(?:\.venv/bin/pytest|pytest|python3?\s+-m\s+(?:pytest|qa_harness\.tc_cli)|"
    r"sh\s+run_tc\.sh|ls\b|cat\b|head\b|tail\b|grep\b|find\b)"
)


def needs_tool_approval(
    tool_name: str,
    args: dict[str, Any],
    approval_mode: str = "auto",
    session_allowed: bool = False,
) -> bool:
    """Return True if a tool call must pause for interactive user approval."""
    if session_allowed:
        return False
    mode = (approval_mode or "auto").strip().lower()
    if mode == "ask":
        return tool_name in ("run_command", "write_file", "edit_file")
    if tool_name == "run_command":
        cmd = str(args.get("command") or "").strip()
        return not bool(_SAFE_AUTO_CMD_RE.match(cmd))
    return False


def format_approval_preview(tool_name: str, args: dict[str, Any]) -> str:
    """Format a concise human-readable preview of a tool action for the approval modal."""
    if tool_name == "run_command":
        return str(args.get("command") or "").strip()
    if tool_name == "write_file":
        return f"Write {args.get('path', '')} ({len(str(args.get('content') or ''))} chars)"
    if tool_name == "edit_file":
        return f"Edit {args.get('path', '')}"
    return json.dumps(args, ensure_ascii=False)[:400]


def resolve_approval(buf: Optional[dict[str, Any]], approval_id: str, decision: str) -> bool:
    """Unblock a paused OpenRouter turn waiting for user approval."""
    if not buf or not approval_id:
        return False
    pending = buf.get("pending_approval")
    if not isinstance(pending, dict) or pending.get("id") != approval_id:
        return False
    ev = pending.get("event")
    if not isinstance(ev, threading.Event):
        return False
    pending["decision"] = decision
    ev.set()
    return True

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file inside the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path inside the workspace."},
                    "start_line": {"type": "integer", "description": "1-indexed start line (default 1)."},
                    "end_line": {"type": "integer", "description": "1-indexed end line inclusive (default 200)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a text file inside the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path inside the workspace."},
                    "content": {"type": "string", "description": "Full file content."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace exact target text inside a workspace file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path inside the workspace."},
                    "target": {"type": "string", "description": "Exact existing text to replace."},
                    "replacement": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draft_test_cases",
            "description": (
                "Register one or more Draft test cases into the active workspace DB "
                "(replaces calling qa_harness.tc_cli directly). Always use this when creating Draft TCs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "description": "List of Draft TC objects to register.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "code": {"type": "string", "description": "Unique TC code, e.g. SD-LOGIN-01."},
                                "module": {"type": "string", "description": "Application/module display name, e.g. Web SauceDemo (start with Web / API / Mobile / DB)."},
                                "title": {"type": "string", "description": "Short test case title."},
                                "pytest_path": {
                                    "type": "string",
                                    "description": "Must include ::test_<func>, e.g. tests/test_saucedemo_login.py::test_login_valid (or tests/<ws>/... for non-default workspace).",
                                },
                                "description": {"type": "string", "description": "Optional summary description."},
                                "priority": {"type": "string", "enum": ["critical", "high", "normal", "low"]},
                                "tags": {"type": "array", "items": {"type": "string"}},
                                "steps": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "action": {"type": "string"},
                                            "test_data": {"type": "string"},
                                            "expected": {"type": "string"},
                                        },
                                        "required": ["action", "expected"],
                                    },
                                },
                                "vars": {
                                    "type": "object",
                                    "description": "Key-value test variables. Keys MUST NOT contain underscore '_' (use e.g. username, password, baseUrl).",
                                },
                            },
                            "required": ["code", "module", "title", "pytest_path"],
                        },
                    },
                },
                "required": ["items"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_page",
            "description": (
                "Open a public http(s) URL in headless Playwright (read-only), auto-dismiss cookie/popup banners, "
                "and return final_url (detecting redirects), page title, dismissed obstacles, visible headings, "
                "form inputs, buttons, and links. Use this before proposing test cases or writing web selectors."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Public http(s) URL to inspect (e.g. https://www.saucedemo.com).",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_test",
            "description": (
                "Execute an approved test file or single test function via sh run_tc.sh "
                "inside the active isolated workspace (auto-normalizes tests/<ws>/ prefix, "
                "records MP4 video, screenshots, and JUnit XML)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pytest_path": {
                        "type": "string",
                        "description": "Path like tests/<ws>/test_login.py or tests/<ws>/test_login.py::test_valid.",
                    },
                    "caps": {
                        "type": "string",
                        "description": "Capability profile: web (default), api, db, android, or ios.",
                        "enum": ["web", "api", "db", "android", "ios"],
                    },
                },
                "required": ["pytest_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Run a shell command in the isolated workspace directory. "
                "Use draft_test_cases to register Draft TCs and run_test to execute approved tests; "
                "never run `cd /workspace`."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute."},
                },
                "required": ["command"],
            },
        },
    },
]


def resolve_openrouter_model(model: Optional[str]) -> str:
    """Map an internal model ID or role label to a live OpenRouter slug (CMS-overridable)."""
    raw = (model or "").strip()
    if raw:
        try:
            from dashboard import cms

            override = cms.resolve_provider_model_id(raw)
            if override:
                return override
        except Exception:
            pass
    if "/" in raw:
        return raw
    low = raw.lower()
    if raw in MODEL_MAP:
        return MODEL_MAP[raw]
    if low in MODEL_MAP:
        return MODEL_MAP[low]
    return os.getenv("OPENROUTER_DEFAULT_MODEL", "google/gemini-2.5-flash-lite").strip() or "google/gemini-2.5-flash-lite"


def _resolve_jailed_path(raw_path: str, session_cwd: Path) -> tuple[Optional[Path], Optional[str]]:
    """Resolve a path strictly inside session_cwd and reject sensitive files/dirs."""
    clean = (raw_path or "").strip()
    if not clean:
        return None, "Path is required"
    base = session_cwd.resolve()
    p = Path(clean)
    if p.is_absolute():
        norm = Path(os.path.normpath(str(p)))
        # Allow absolute path only if lexically inside base or session_cwd
        try:
            rel_parts = norm.relative_to(base)
        except ValueError:
            try:
                rel_parts = norm.relative_to(session_cwd)
            except ValueError:
                return None, f"Path outside workspace jail: {clean}"
        rel_str = rel_parts.as_posix()
        candidate = base / rel_parts
    else:
        rel_norm = os.path.normpath(clean)
        if rel_norm == ".." or rel_norm.startswith("../") or "/../" in rel_norm:
            return None, f"Path traversal blocked: {clean}"
        rel_str = rel_norm
        candidate = base / rel_norm

    if _FORBIDDEN_NAME_RE.search(rel_str):
        return None, f"Access to protected path blocked: {rel_str}"
    return candidate, None


def _truncate_output(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def execute_tool(
    name: str,
    args: dict[str, Any],
    *,
    workspace_id: str,
    root_dir: Path,
    session_cwd: Path,
    cmd_timeout: int = 120,
) -> tuple[str, bool]:
    """Execute one workspace-jailed tool call with host paths sanitized from output."""
    out_txt, is_err = _execute_tool_raw(
        name,
        args,
        workspace_id=workspace_id,
        root_dir=root_dir,
        session_cwd=session_cwd,
        cmd_timeout=cmd_timeout,
    )
    cleaned = secrets_crypto.sanitize_paths(out_txt, session_cwd)
    cleaned = secrets_crypto.sanitize_paths(cleaned, root_dir)
    return cleaned, is_err


def _execute_tool_raw(
    name: str,
    args: dict[str, Any],
    *,
    workspace_id: str,
    root_dir: Path,
    session_cwd: Path,
    cmd_timeout: int = 120,
) -> tuple[str, bool]:
    """Execute one workspace-jailed tool call. Returns (output_text, is_error)."""
    # Runtime QA scope guard for non-default workspaces
    violation = check_tool_action(workspace_id, name, args, root_dir, session_cwd)
    if violation:
        return f"BLOCKED by QA Scope Guard: {violation}", True

    if name == "read_file":
        target, err = _resolve_jailed_path(str(args.get("path") or ""), session_cwd)
        if err or target is None:
            return f"ERROR: {err}", True
        if not target.is_file():
            return f"ERROR: File not found: {args.get('path')}", True
        try:
            start_line = max(1, int(args.get("start_line") or 1))
            end_line = max(start_line, int(args.get("end_line") or 200))
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            snippet = "\n".join(f"{i}: {ln}" for i, ln in enumerate(lines[start_line - 1:end_line], start=start_line))
            return _truncate_output(snippet), False
        except Exception as exc:
            return f"ERROR: {exc}", True

    if name == "write_file":
        target, err = _resolve_jailed_path(str(args.get("path") or ""), session_cwd)
        if err or target is None:
            return f"ERROR: {err}", True
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            content = str(args.get("content") or "")
            target.write_text(content, encoding="utf-8")
            return f"OK: Wrote {len(content)} chars to {args.get('path')}", False
        except Exception as exc:
            return f"ERROR: {exc}", True

    if name == "edit_file":
        target, err = _resolve_jailed_path(str(args.get("path") or ""), session_cwd)
        if err or target is None:
            return f"ERROR: {err}", True
        if not target.is_file():
            return f"ERROR: File not found: {args.get('path')}", True
        needle = str(args.get("target") or "")
        repl = str(args.get("replacement") or "")
        if not needle:
            return "ERROR: target text is required", True
        try:
            body = target.read_text(encoding="utf-8")
            if needle not in body:
                return "ERROR: target text not found in file", True
            updated = body.replace(needle, repl, 1)
            target.write_text(updated, encoding="utf-8")
            return f"OK: Updated {args.get('path')}", False
        except Exception as exc:
            return f"ERROR: {exc}", True

    if name == "draft_test_cases":
        raw_items = args.get("items")
        if raw_items is None and "code" in args:
            raw_items = [args]
        if isinstance(raw_items, dict):
            raw_items = [raw_items]
        if not isinstance(raw_items, list) or not raw_items:
            return "ERROR: 'items' must be a non-empty array of Draft TC objects", True
        ws_clean = (workspace_id or "default").strip() or "default"

        def _camel_var_key(k: str) -> str:
            ks = str(k).strip()
            if "_" not in ks:
                return ks
            parts = [p for p in ks.split("_") if p]
            if not parts:
                return "var"
            return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:])

        normalized_items = []
        for item in raw_items:
            if isinstance(item, dict):
                if ws_clean != "default" and isinstance(item.get("pytest_path"), str):
                    pp = item["pytest_path"].strip()
                    while pp.startswith("./"):
                        pp = pp[2:]
                    expected_prefix = f"tests/{ws_clean}/"
                    if pp.startswith("tests/") and not pp.startswith(expected_prefix) and ".." not in pp:
                        item = {**item, "pytest_path": expected_prefix + pp[len("tests/"):]}
                for vkey in ("vars", "test_vars"):
                    raw_v = item.get(vkey)
                    if isinstance(raw_v, dict):
                        item = {**item, vkey: {_camel_var_key(k): v for k, v in raw_v.items()}}
            normalized_items.append(item)
        raw_items = normalized_items
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "qa_harness.tc_cli", "draft", "--json", json.dumps(raw_items)],
                cwd=str(session_cwd),
                env=build_workspace_env(os.environ, root_dir, workspace_id, session_cwd),
                capture_output=True,
                text=True,
                timeout=60,
            )
            combined = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
            return _truncate_output(f"exit_code={proc.returncode}\n{combined}"), proc.returncode != 0
        except subprocess.TimeoutExpired:
            return "ERROR: draft_test_cases timed out after 60s", True
        except Exception as exc:
            return f"ERROR: {exc}", True

    if name == "inspect_page":
        url = str(args.get("url") or "").strip()
        err = validate_public_url(url)
        if err:
            return f"ERROR: {err}", True
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "qa_harness.page_inspector", url],
                cwd=str(session_cwd),
                env=build_workspace_env(os.environ, root_dir, workspace_id, session_cwd),
                capture_output=True,
                text=True,
                timeout=min(cmd_timeout, 40),
            )
            out = (proc.stdout or "").strip()
            if not out and proc.stderr:
                out = proc.stderr.strip()
            return _truncate_output(out or f"exit_code={proc.returncode}"), proc.returncode != 0
        except subprocess.TimeoutExpired:
            return "ERROR: inspect_page timed out after 40s", True
        except Exception as exc:
            return f"ERROR: {exc}", True

    if name == "run_test":
        raw_pp = str(args.get("pytest_path") or "").strip()
        if not raw_pp:
            return "ERROR: 'pytest_path' is required", True
        while raw_pp.startswith("./"):
            raw_pp = raw_pp[2:]
        file_part = raw_pp.split("::", 1)[0]
        if ".." in Path(file_part).parts:
            return f"ERROR: Path traversal blocked: {raw_pp}", True
        ws_clean = (workspace_id or "default").strip() or "default"
        norm_pp = raw_pp
        if ws_clean != "default":
            expected_prefix = f"tests/{ws_clean}/"
            if norm_pp.startswith(expected_prefix):
                pass
            elif norm_pp.startswith(f"{ws_clean}/"):
                norm_pp = "tests/" + norm_pp
            elif norm_pp.startswith("tests/"):
                norm_pp = expected_prefix + norm_pp[len("tests/"):]
            else:
                norm_pp = expected_prefix + norm_pp
        elif not norm_pp.startswith("tests/"):
            norm_pp = "tests/" + norm_pp
        caps = str(args.get("caps") or "web").strip().lower()
        if caps not in ("web", "api", "db", "android", "ios"):
            caps = "web"
        try:
            proc = subprocess.run(
                ["sh", "run_tc.sh", caps, norm_pp],
                cwd=str(session_cwd),
                env=build_workspace_env(os.environ, root_dir, workspace_id, session_cwd),
                capture_output=True,
                text=True,
                timeout=cmd_timeout,
            )
            combined = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
            return _truncate_output(f"exit_code={proc.returncode}\n{combined}"), proc.returncode != 0
        except subprocess.TimeoutExpired:
            return f"ERROR: run_test timed out after {cmd_timeout}s", True
        except Exception as exc:
            return f"ERROR: {exc}", True

    if name == "run_command":
        cmd = str(args.get("command") or "").strip()
        if not cmd:
            return "ERROR: command is required", True
        # Auto-prefix bare qa_harness.tc_cli / tc_cli invocations so models don't hit exit 127
        if re.match(r"^(?:qa_harness\.tc_cli|tc_cli)(?:\s|$)", cmd):
            cmd = re.sub(
                r"^(?:qa_harness\.tc_cli|tc_cli)\b",
                f'"{sys.executable}" -m qa_harness.tc_cli',
                cmd,
                count=1,
            )
        # Extra check for direct shell access to protected files/dirs
        if _FORBIDDEN_NAME_RE.search(cmd):
            return "BLOCKED: Access to protected files (.env*, AGENTS.md, docs/) is not allowed", True
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(session_cwd),
                env=build_workspace_env(os.environ, root_dir, workspace_id, session_cwd),
                capture_output=True,
                text=True,
                timeout=cmd_timeout,
            )
            combined = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
            return _truncate_output(f"exit_code={proc.returncode}\n{combined}"), proc.returncode != 0
        except subprocess.TimeoutExpired:
            return f"ERROR: Command timed out after {cmd_timeout}s", True
        except Exception as exc:
            return f"ERROR: {exc}", True

    return f"ERROR: Unknown tool '{name}'", True


def call_openrouter(
    messages: list[dict[str, Any]],
    model: str,
    tools: Optional[list[dict[str, Any]]] = None,
    api_key: Optional[str] = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """Send a chat completion request to OpenRouter using stdlib urllib."""
    key = (api_key or os.getenv("OPENROUTER_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not configured")

    base_url = os.getenv("OPENROUTER_BASE_URL", OPENROUTER_BASE_URL).rstrip("/")
    data_col = os.getenv("OPENROUTER_DATA_COLLECTION", OPENROUTER_DATA_COLLECTION).strip().lower() or "deny"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "provider": {"data_collection": data_col},
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://mahyrai.local",
            "X-Title": "mahyrAI",
        },
        method="POST",
    )
    retryable_codes = (429, 500, 502, 503, 504)
    backoffs = (1.0, 2.0)
    last_err: Optional[Exception] = None
    for attempt in range(len(backoffs) + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            last_err = RuntimeError(f"OpenRouter HTTP {exc.code}: {detail}")
            if exc.code in retryable_codes and attempt < len(backoffs):
                time.sleep(backoffs[attempt])
                continue
            raise last_err from exc
        except urllib.error.URLError as exc:
            last_err = RuntimeError(f"OpenRouter connection error: {exc.reason}")
            if attempt < len(backoffs):
                time.sleep(backoffs[attempt])
                continue
            raise last_err from exc
    raise last_err or RuntimeError("OpenRouter request failed")


def _trim_history(messages: list[dict[str, Any]], limit: int = MAX_HISTORY_MESSAGES) -> list[dict[str, Any]]:
    if len(messages) <= limit:
        return messages
    system_msgs = [m for m in messages[:1] if m.get("role") == "system"]
    tail = messages[-(limit - len(system_msgs)):]
    # Avoid starting tail with orphaned tool responses
    while tail and tail[0].get("role") == "tool":
        tail.pop(0)
    return system_msgs + tail


def run_openrouter_turn(
    *,
    sid: str,
    sdir: Path,
    system_ctx: str,
    user_prompt: str,
    model: Optional[str],
    resume: bool,
    do_handoff: bool,
    root_dir: Path,
    session_cwd: Path,
    workspace_id: str,
    buf: dict[str, Any],
    emit: Callable[[dict[str, Any]], None],
    max_turns: int = 30,
    max_tokens_per_turn: int = 250_000,
    api_key: Optional[str] = None,
    llm_call: Optional[Callable[..., dict[str, Any]]] = None,
    cmd_timeout: int = 120,
    approval_mode: str = "auto",
    approval_timeout: int = 300,
) -> tuple[str, dict[str, Any], int, float, int, Optional[str]]:
    """Run one agentic OpenRouter turn with tool calling and emit stream events.

    Returns (status, result_ev, total_tokens, cost_usd, num_turns, error_detail).
    """
    started = time.time()
    or_model = resolve_openrouter_model(model)
    hist_path = sdir / "openrouter_messages.json"
    caller = llm_call or call_openrouter

    messages: list[dict[str, Any]] = []
    if resume and not do_handoff and hist_path.is_file():
        try:
            loaded = json.loads(hist_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                messages = loaded
        except (json.JSONDecodeError, OSError):
            messages = []

    effective_sys = f"{system_ctx}{_OPENROUTER_ACTION_RULES}" if system_ctx.strip() else _OPENROUTER_ACTION_RULES.strip()
    if not messages:
        messages.append({"role": "system", "content": effective_sys})
    elif messages[0].get("role") == "system":
        messages[0]["content"] = effective_sys

    messages.append({"role": "user", "content": user_prompt})

    session_ref = f"or-{sid}"
    emit({
        "type": "system",
        "subtype": "init",
        "session_id": session_ref,
        "model": or_model,
        "provider": "openrouter",
    })

    total_in = 0
    total_out = 0
    total_tokens = 0
    last_ctx_tokens = 0
    total_cost = 0.0
    turns = 0
    final_text = ""
    status = "error"
    error_detail: Optional[str] = None
    result_subtype = "error"

    for _ in range(max(1, int(max_turns))):
        if buf.get("stopped"):
            status = "stopped"
            result_subtype = "stopped"
            break

        turns += 1
        buf["last"] = time.time()
        empty_retry = 0
        resp = {}
        msg = {}
        text = ""
        tool_calls = []
        while True:
            try:
                resp = caller(messages, or_model, tools=TOOLS_SCHEMA, api_key=api_key)
            except Exception as exc:
                error_detail = str(exc)
                status = "error"
                result_subtype = "error"
                resp = None
                break

            usage = resp.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
            step_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
            step_cost = float(usage.get("cost") or 0.0)
            total_in += in_tok
            total_out += out_tok
            total_tokens += step_tok
            if step_tok > 0:
                last_ctx_tokens = step_tok
            total_cost += step_cost

            choices = resp.get("choices") or []
            if not choices:
                error_detail = "OpenRouter returned empty choices"
                status = "error"
                result_subtype = "error"
                resp = None
                break

            msg = choices[0].get("message") or {}
            text = msg.get("content") or ""
            if isinstance(text, list):
                text = "\n".join(str(part.get("text") or "") for part in text if isinstance(part, dict))
            tool_calls = msg.get("tool_calls") or []
            if text.strip() or tool_calls:
                break
            if empty_retry < 2:
                empty_retry += 1
                time.sleep(1.0)
                continue
            error_detail = "Provider returned an empty response"
            status = "error"
            result_subtype = "error"
            resp = None
            break

        if resp is None:
            break

        assistant_record: dict[str, Any] = {"role": "assistant", "content": text or ""}
        if tool_calls:
            assistant_record["tool_calls"] = tool_calls
        messages.append(assistant_record)

        content_blocks: list[dict[str, Any]] = []
        if text:
            final_text = text
            content_blocks.append({"type": "text", "text": text})
        for tc in tool_calls:
            fn = tc.get("function") or {}
            tname = str(fn.get("name") or "")
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}
            tc_id = tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"
            content_blocks.append({"type": "tool_use", "id": tc_id, "name": tname, "input": parsed_args})

        if content_blocks:
            emit({"type": "assistant", "message": {"content": content_blocks}})

        if max_tokens_per_turn > 0 and total_tokens >= max_tokens_per_turn and tool_calls:
            status = "cut"
            result_subtype = "cut"
            error_detail = f"Token cap per turn reached ({total_tokens} >= {max_tokens_per_turn})"
            break

        if not tool_calls:
            status = "done"
            result_subtype = "success"
            break

        tool_result_blocks: list[dict[str, Any]] = []
        for tc in tool_calls:
            if buf.get("stopped"):
                status = "stopped"
                result_subtype = "stopped"
                break
            fn = tc.get("function") or {}
            tname = str(fn.get("name") or "")
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}
            tc_id = tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"
            if needs_tool_approval(
                tname,
                parsed_args,
                approval_mode=approval_mode,
                session_allowed=bool(buf.get("approval_session_allowed")),
            ):
                aid = f"apr_{uuid.uuid4().hex[:8]}"
                wait_ev = threading.Event()
                preview = format_approval_preview(tname, parsed_args)
                pending = {
                    "id": aid,
                    "event": wait_ev,
                    "decision": None,
                    "tool": tname,
                    "preview": preview,
                }
                buf["pending_approval"] = pending
                emit({
                    "type": "approval_request",
                    "approval_id": aid,
                    "tool": tname,
                    "args": parsed_args,
                    "preview": preview,
                })
                wait_started = time.time()
                while not wait_ev.is_set() and not buf.get("stopped"):
                    if time.time() - wait_started >= approval_timeout:
                        break
                    wait_ev.wait(timeout=0.25)
                    buf["last"] = time.time()
                decision = pending.get("decision")
                buf.pop("pending_approval", None)
                if buf.get("stopped"):
                    status = "stopped"
                    result_subtype = "stopped"
                    break
                if decision == "allow_session":
                    buf["approval_session_allowed"] = True
                    emit({"type": "approval_resolved", "approval_id": aid, "tool": tname, "decision": "allow_session"})
                elif decision == "allow":
                    emit({"type": "approval_resolved", "approval_id": aid, "tool": tname, "decision": "allow"})
                else:
                    res_dec = "reject" if decision == "reject" else "timeout"
                    emit({"type": "approval_resolved", "approval_id": aid, "tool": tname, "decision": res_dec})
                    rej_txt = f"[APPROVAL REJECTED] User rejected tool '{tname}'. Ask the user how they would like to proceed."
                    messages.append({"role": "tool", "tool_call_id": tc_id, "content": rej_txt})
                    tool_result_blocks.append({
                        "type": "tool_result",
                        "tool_use_id": tc_id,
                        "content": rej_txt,
                        "is_error": True,
                    })
                    continue

            out_txt, is_err = execute_tool(
                tname,
                parsed_args,
                workspace_id=workspace_id,
                root_dir=root_dir,
                session_cwd=session_cwd,
                cmd_timeout=cmd_timeout,
            )
            messages.append({"role": "tool", "tool_call_id": tc_id, "content": out_txt})
            tool_result_blocks.append({
                "type": "tool_result",
                "tool_use_id": tc_id,
                "content": out_txt,
                "is_error": is_err,
            })

        if tool_result_blocks:
            emit({"type": "user", "message": {"content": tool_result_blocks}})
        buf["last"] = time.time()

        if buf.get("stopped") or buf.get("interrupt"):
            status = "stopped"
            result_subtype = "stopped"
            break
    else:
        status = "cut"
        result_subtype = "cut"
        error_detail = f"Max turns reached ({max_turns})"

    try:
        hist_path.write_text(json.dumps(_trim_history(messages), ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    result_ev: dict[str, Any] = {
        "type": "result",
        "subtype": result_subtype,
        "session_id": session_ref,
        "result": final_text,
        "duration_ms": round((time.time() - started) * 1000),
        "num_turns": turns,
        "provider": "openrouter",
        "model": or_model,
        "usage": {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "total_tokens": total_tokens,
            "context_tokens": last_ctx_tokens or total_tokens,
            "cost_usd": round(total_cost, 6),
        },
    }
    if error_detail:
        result_ev["error"] = error_detail
    emit(result_ev)
    return status, result_ev, total_tokens, round(total_cost, 6), turns, error_detail
