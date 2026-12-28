"""Runtime QA scope guard for non-default workspaces.

Deterministically blocks out-of-scope agent tool calls (git operations,
starting local web/app servers, and file writes outside tests/<workspace_id>/)
during live streaming execution in dashboard/ai_harness.py.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any, Optional

_SHELL_TOOL_TOKENS = ("command", "shell", "bash", "terminal", "exec")
_WRITE_TOOL_TOKENS = ("write", "edit", "replace", "create_file", "patch")

_BLOCKED_GIT_RE = re.compile(
    r"(?:^|[;&|]\s*|\n\s*|\$\(\s*)git\s+"
    r"(?:checkout|switch|branch|commit|push|pull|fetch|clone|init|reset|"
    r"rebase|merge|stash|tag|remote|add|rm|mv)\b",
    re.IGNORECASE,
)

_BLOCKED_SERVER_RE = re.compile(
    r"\b(?:uvicorn|gunicorn|flask\s+run|http\.server|SimpleHTTPServer|"
    r"npm\s+run\s+(?:dev|start)|yarn\s+(?:dev|start)|pnpm\s+(?:dev|start)|"
    r"php\s+-S|vite|next\s+dev|live-server|serve\s+-)\b",
    re.IGNORECASE,
)

_BLOCKED_DESKTOP_RE = re.compile(
    r"(?:^|[;&|]\s*|\n\s*|\$\(\s*)(?:electron|tauri|pyinstaller|py2app|open\s+-a|osascript|xdotool|wmctrl)\b"
    r"|\b(?:tkinter|PyQt[56]|PySide[26]|wxPython|pyautogui|pynput|electron-builder)\b",
    re.IGNORECASE,
)

_DESKTOP_BLOCK_REASON = (
    "Building or automating desktop GUI apps is not allowed in QA workspaces "
    "(supported: Web, API, DB, Mobile)."
)

_BLOCKED_SHELL_WRITE_RE = re.compile(
    r"(?:^|[;&|]\s*|\n\s*)(?:mkdir|touch|cp|mv|rm|tee|cat\s+>|chmod|ln)\b"
    r"[^\n;&|]*"
    r"(?:^|[\s'\"=/])(?:apps/|dashboard/|qa_harness/|config/|\.env|AGENTS\.md|docs/)",
    re.IGNORECASE,
)

_CMD_KEYS = ("CommandLine", "command", "cmd")
_PATH_KEYS = ("Path", "path", "TargetFile", "target_file", "file_path", "filename")
_CONTENT_KEYS = ("Content", "content", "Replacement", "replacement", "new_string", "CodeContent")


def _extract_content_texts(params: Any) -> list[str]:
    texts: list[str] = []
    if not isinstance(params, dict):
        return texts
    for k in _CONTENT_KEYS:
        val = params.get(k)
        if isinstance(val, str) and val:
            texts.append(val)
    edits = params.get("Edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                for k in _CONTENT_KEYS:
                    val = item.get(k)
                    if isinstance(val, str) and val:
                        texts.append(val)
    return texts


def _safe_ws(workspace_id: str) -> str:
    ws = (workspace_id or "default").strip() or "default"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", ws).strip("._") or "workspace"


def _is_within(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def _extract_command(params: Any) -> str:
    if isinstance(params, str):
        return params
    if isinstance(params, dict):
        for k in _CMD_KEYS:
            val = params.get(k)
            if isinstance(val, str) and val.strip():
                return val
    return ""


def _extract_path(params: Any) -> str:
    if isinstance(params, dict):
        for k in _PATH_KEYS:
            val = params.get(k)
            if isinstance(val, str) and val.strip():
                return val
    return ""


def check_tool_action(
    workspace_id: str,
    tool_name: str,
    params: Any,
    root_dir: Path,
    ws_cwd: Path,
) -> Optional[str]:
    """Return a user-facing violation reason if a tool action exceeds QA scope."""
    ws = (workspace_id or "default").strip() or "default"
    if ws == "default":
        return None

    name_low = (tool_name or "").strip().lower()
    if any(tok in name_low for tok in _SHELL_TOOL_TOKENS):
        cmd = _extract_command(params)
        if not cmd:
            return None
        if _BLOCKED_GIT_RE.search(cmd):
            return "Git operations are not allowed in QA workspaces."
        if _BLOCKED_SERVER_RE.search(cmd):
            return "Starting local web/app servers is not allowed in QA workspaces."
        if _BLOCKED_DESKTOP_RE.search(cmd):
            return _DESKTOP_BLOCK_REASON
        if _BLOCKED_SHELL_WRITE_RE.search(cmd):
            return "Modifying files outside tests/<workspace_id>/ is not allowed in QA workspaces."
        return None

    if any(tok in name_low for tok in _WRITE_TOOL_TOKENS):
        raw_path = _extract_path(params)
        if not raw_path:
            return None
        safe = _safe_ws(ws)
        cand = Path(raw_path)
        resolved = (cand if cand.is_absolute() else ws_cwd / cand).resolve(strict=False)
        root_resolved = root_dir.resolve(strict=False)
        allowed_ws_dir = (root_dir / "tests" / safe).resolve(strict=False)
        path_allowed = _is_within(resolved, allowed_ws_dir)
        if not path_allowed and not _is_within(resolved, root_resolved):
            tmp_roots = (
                Path(tempfile.gettempdir()).resolve(strict=False),
                Path("/tmp").resolve(strict=False),
            )
            path_allowed = any(_is_within(resolved, base) for base in tmp_roots)
        if not path_allowed:
            return (
                f"Writing outside tests/{safe}/ is not allowed in QA workspaces "
                f"(blocked path: {cand.name or raw_path})."
            )
        for text in _extract_content_texts(params):
            if _BLOCKED_DESKTOP_RE.search(text):
                return _DESKTOP_BLOCK_REASON
        return None

    return None


def check_raw_event(
    raw: dict,
    workspace_id: str,
    root_dir: Path,
    ws_cwd: Path,
) -> Optional[str]:
    """Inspect a raw streaming event (agy step_update or Anthropic tool_use)."""
    ws = (workspace_id or "default").strip() or "default"
    if ws == "default" or not isinstance(raw, dict):
        return None

    if raw.get("event") == "step_update":
        su = raw.get("step_update") or {}
        if not isinstance(su, dict):
            return None
        tinfo = su.get("tool_info") or {}
        if not isinstance(tinfo, dict):
            tinfo = {}
        tool_name = (
            su.get("tool_name")
            or tinfo.get("name")
            or su.get("name")
            or su.get("step_type")
            or ""
        )
        params = tinfo.get("parameters") or su.get("input")
        return check_tool_action(ws, str(tool_name), params, root_dir, ws_cwd)

    if raw.get("type") == "stream_event":
        ev = raw.get("event") or {}
        if isinstance(ev, dict) and ev.get("type") == "content_block_start":
            cb = ev.get("content_block") or {}
            if isinstance(cb, dict) and cb.get("type") == "tool_use":
                return check_tool_action(
                    ws, str(cb.get("name") or ""), cb.get("input"), root_dir, ws_cwd
                )

    return None
