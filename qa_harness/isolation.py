"""Per-workspace working directory isolation for QA AI agent sessions.

For non-'default' workspaces, creates dashboard/ai_workspaces/<ws>/ containing
only runtime symlinks (helpers, qa_harness, db.py, run_tc.sh, and tests/<ws>/)
— excluding AGENTS.md, docs/, .git/, .env*, and other workspaces' test scripts.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT_LINKS = (
    ".venv",
    "qa_harness",
    "config",
    "db.py",
    "secrets_crypto.py",
    "workspace_guard.py",
    "run_tc.sh",
    "record_cli_run.py",
    "conftest.py",
)

SHARED_TEST_HELPERS = (
    "__init__.py",
    "web_helpers.py",
    "api_helpers.py",
    "mobile_helpers.py",
    "evidence.py",
    "tcdata.py",
)


def _ensure_symlink(link_path: Path, target_path: Path) -> None:
    if link_path.is_symlink():
        if link_path.resolve(strict=False) == target_path.resolve(strict=False):
            return
        link_path.unlink()
    elif link_path.exists():
        return
    link_path.symlink_to(target_path)


def prepare_workspace_cwd(root_dir: Path, workspace_id: str) -> Path:
    """Return isolated cwd for non-default workspaces, or root_dir for default."""
    ws = (workspace_id or "default").strip() or "default"
    if ws == "default":
        return root_dir

    safe_ws = re.sub(r"[^A-Za-z0-9_.-]+", "_", ws).strip("._") or "workspace"
    ws_cwd = root_dir / "dashboard" / "ai_workspaces" / safe_ws
    ws_cwd.mkdir(parents=True, exist_ok=True)

    for name in ROOT_LINKS:
        src = root_dir / name
        if src.exists():
            _ensure_symlink(ws_cwd / name, src)

    ws_tests = ws_cwd / "tests"
    ws_tests.mkdir(parents=True, exist_ok=True)
    for helper in SHARED_TEST_HELPERS:
        src = root_dir / "tests" / helper
        if src.exists():
            _ensure_symlink(ws_tests / helper, src)

    real_ws_tests = root_dir / "tests" / safe_ws
    real_ws_tests.mkdir(parents=True, exist_ok=True)
    _ensure_symlink(ws_tests / safe_ws, real_ws_tests)
    return ws_cwd


def build_workspace_env(
    base_env: dict[str, str],
    root_dir: Path,
    workspace_id: str,
    ws_cwd: Path,
) -> dict[str, str]:
    """Build subprocess environment with git-ceiling isolation for non-default workspaces."""
    ws = (workspace_id or "default").strip() or "default"
    env = {**base_env, "WORKSPACE_ID": ws, "PYTHONPATH": str(root_dir)}
    if ws != "default":
        env["GIT_CEILING_DIRECTORIES"] = str(ws_cwd.parent)
        env["GIT_DISCOVERY_ACROSS_FILESYSTEM"] = "0"
    return env
