"""Unit tests for qa_harness/scope_guard.py and git-ceiling env isolation."""
from __future__ import annotations

from pathlib import Path

from qa_harness.isolation import build_workspace_env, prepare_workspace_cwd
from qa_harness.scope_guard import check_raw_event, check_tool_action


def _setup_ws(tmp_path: Path, ws: str = "furqon-ws") -> tuple[Path, Path]:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    ws_cwd = prepare_workspace_cwd(root, ws)
    return root, ws_cwd


def test_allowed_qa_actions_for_non_default_workspace(tmp_path):
    root, ws_cwd = _setup_ws(tmp_path, "furqon-ws")
    for cmd in (
        "sh run_tc.sh chrome tests/furqon-ws/test_login.py",
        ".venv/bin/pytest tests/furqon-ws/ -q",
        ".venv/bin/python -m qa_harness.tc_cli draft --json '{}'",
    ):
        assert check_tool_action("furqon-ws", "run_command", {"CommandLine": cmd}, root, ws_cwd) is None

    assert (
        check_tool_action(
            "furqon-ws",
            "write_file",
            {"Path": str(root / "tests" / "furqon-ws" / "test_login.py")},
            root,
            ws_cwd,
        )
        is None
    )
    assert (
        check_tool_action(
            "furqon-ws",
            "write_file",
            {"Path": "tests/furqon-ws/test_wallet.py"},
            root,
            ws_cwd,
        )
        is None
    )


def test_blocked_git_server_and_shell_writes(tmp_path):
    root, ws_cwd = _setup_ws(tmp_path, "furqon-ws")
    for cmd in (
        "git checkout -b feat/fintech-demo-app",
        "git push origin master",
        "git clone https://github.com/org/repo.git",
        "python -m http.server 8090",
        "uvicorn apps.finflow.app:app --port 8090",
        "flask run",
        "npm run dev",
        "mkdir -p apps/finflow",
    ):
        reason = check_tool_action("furqon-ws", "run_command", {"CommandLine": cmd}, root, ws_cwd)
        assert reason, f"Expected command to be blocked: {cmd}"


def test_blocked_file_writes_outside_workspace_tests(tmp_path):
    root, ws_cwd = _setup_ws(tmp_path, "furqon-ws")
    for tool_name, target in (
        ("write_file", str(root / "apps" / "finflow" / "app.py")),
        ("edit_file", str(root / "dashboard" / "app.py")),
        ("write_file", str(root / "tests" / "rista-ws" / "test_other.py")),
        ("write_file", str(root / ".env.production")),
        ("edit_file", "apps/finflow/index.html"),
    ):
        reason = check_tool_action("furqon-ws", tool_name, {"Path": target}, root, ws_cwd)
        assert reason, f"Expected write to be blocked: {target}"


def test_check_raw_event_blocks_non_default_and_allows_default(tmp_path):
    root, ws_cwd = _setup_ws(tmp_path, "furqon-ws")
    ev = {
        "event": "step_update",
        "step_update": {
            "tool_name": "run_command",
            "tool_info": {"parameters": {"CommandLine": "git checkout -b feat/fintech-demo-app"}},
        },
    }
    assert check_raw_event(ev, "furqon-ws", root, ws_cwd) is not None
    assert check_raw_event(ev, "default", root, root) is None


def test_build_workspace_env_sets_git_ceiling_for_non_default(tmp_path):
    root, ws_cwd = _setup_ws(tmp_path, "furqon-ws")
    env_ws = build_workspace_env({"PATH": "/usr/bin"}, root, "furqon-ws", ws_cwd)
    assert env_ws["WORKSPACE_ID"] == "furqon-ws"
    assert env_ws["PYTHONPATH"] == str(root)
    assert env_ws["GIT_CEILING_DIRECTORIES"] == str(ws_cwd.parent)
    assert env_ws["GIT_DISCOVERY_ACROSS_FILESYSTEM"] == "0"

    env_def = build_workspace_env({"PATH": "/usr/bin"}, root, "default", root)
    assert env_def["WORKSPACE_ID"] == "default"
    assert "GIT_CEILING_DIRECTORIES" not in env_def


def test_blocked_desktop_app_commands_and_scripts(tmp_path):
    root, ws_cwd = _setup_ws(tmp_path, "furqon-ws")
    for cmd in (
        "electron .",
        "open -a Calculator",
        "osascript -e 'display dialog \"hi\"'",
        "python -c \"import tkinter\"",
    ):
        reason = check_tool_action("furqon-ws", "run_command", {"CommandLine": cmd}, root, ws_cwd)
        assert reason and "desktop" in reason.lower(), f"Expected desktop block for: {cmd}"
        assert check_tool_action("default", "run_command", {"CommandLine": cmd}, root, root) is None

    for content in ("import tkinter as tk\nroot = tk.Tk()\n", "import pyautogui\npyautogui.click(10, 10)\n"):
        params = {"Path": str(root / "tests" / "furqon-ws" / "test_desktop.py"), "Content": content}
        reason = check_tool_action("furqon-ws", "write_file", params, root, ws_cwd)
        assert reason and "desktop" in reason.lower(), f"Expected desktop script block for: {content!r}"
        assert check_tool_action("default", "write_file", params, root, root) is None

    # Edits list payload with desktop GUI library must also be blocked
    edit_params = {
        "Path": str(root / "tests" / "furqon-ws" / "test_gui.py"),
        "Edits": [{"Target": "pass", "Replacement": "from PyQt6.QtWidgets import QApplication"}],
    }
    assert check_tool_action("furqon-ws", "edit_file", edit_params, root, ws_cwd) is not None
