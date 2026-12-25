"""Structured CLI for AI QA agents to list, draft, and approve test cases safely.

Usage (always scoped to active WORKSPACE_ID / db.resolve_workspace()):
  .venv/bin/python -m qa_harness.tc_cli list
  .venv/bin/python -m qa_harness.tc_cli draft --json '<obj_or_list>'
  .venv/bin/python -m qa_harness.tc_cli draft --file draft.json
  .venv/bin/python -m qa_harness.tc_cli draft --file -
  .venv/bin/python -m qa_harness.tc_cli approve CODE1 CODE2
  .venv/bin/python -m qa_harness.tc_cli reject CODE1 CODE2
  .venv/bin/python -m qa_harness.tc_cli note add --summary "..." [--category bug|lesson|note] [--module "..."] [--code ...]
  .venv/bin/python -m qa_harness.tc_cli note list [--status open|resolved] [--category bug|lesson|note] [--limit 20]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Optional

import db


def _emit(payload: dict, *, err: bool = False) -> None:
    stream = sys.stderr if err else sys.stdout
    stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _decode_pytest_path(raw_val: Optional[str]) -> str:
    if not raw_val:
        return ""
    try:
        parsed = json.loads(raw_val)
        return str(parsed) if parsed is not None else ""
    except (json.JSONDecodeError, TypeError):
        return str(raw_val)


def _validate_draft_item(item: object, idx: int, ws: str) -> dict:
    prefix = f"item[{idx}]"
    if not isinstance(item, dict):
        raise ValueError(f"{prefix}: must be a JSON object")

    code = str(item.get("code") or "").strip()
    title = str(item.get("title") or "").strip()
    module = str(item.get("module") or "").strip()
    if not code or not title or not module:
        raise ValueError(f"{prefix}: 'code', 'title', and 'module' are required")

    pytest_path = item.get("pytest_path")
    sample_dir = "tests/" if ws == "default" else f"tests/{ws}/"
    if not isinstance(pytest_path, str) or not pytest_path.strip():
        raise ValueError(
            f"{prefix}: 'pytest_path' is required (e.g. '{sample_dir}test_app_journey.py::test_case_name')"
        )
    pp = pytest_path.strip()
    file_part = pp.split("::", 1)[0].strip()
    while file_part.startswith("./"):
        file_part = file_part[2:]
    if ".." in Path(file_part).parts:
        raise ValueError(f"{prefix}: path traversal '..' is forbidden in pytest_path '{pp}'")
    if ws != "default":
        expected_prefix = f"tests/{ws}/"
        if not file_part.startswith(expected_prefix):
            raise ValueError(
                f"{prefix}: pytest_path '{pp}' must be under '{expected_prefix}' "
                f"for workspace '{ws}'"
            )
    if "-SUITE-" not in code.upper():
        pp_parts = pp.split("::")
        if len(pp_parts) < 2 or not re.match(r"^test_[A-Za-z0-9_]+$", pp_parts[-1].strip()):
            raise ValueError(
                f"{prefix}: pytest_path '{pp}' must include '::test_<func>' "
                f"for single TCs (e.g. '{file_part}::test_login_valid')"
            )
    pytest_path = pp

    has_vars = item.get("vars") is not None
    has_test_vars = item.get("test_vars") is not None
    if has_vars and has_test_vars:
        raise ValueError(f"{prefix}: provide either 'vars' or 'test_vars', not both")
    raw_vars = item.get("vars") if has_vars else item.get("test_vars")
    clean_vars: Optional[dict] = None
    if raw_vars is not None:
        if not isinstance(raw_vars, dict):
            raise ValueError(f"{prefix}: 'vars' must be a JSON object")
        clean_vars = {}
        for k, v in raw_vars.items():
            ks = str(k).strip()
            if not ks:
                raise ValueError(f"{prefix}: 'vars' keys must be non-empty")
            if "_" in ks:
                raise ValueError(
                    f"{prefix}: 'vars' key '{ks}' must not contain '_' (editable test_vars convention)"
                )
            clean_vars[ks] = v

    raw_steps = item.get("steps")
    clean_steps: Optional[list[dict]] = None
    if raw_steps is not None:
        if not isinstance(raw_steps, list):
            raise ValueError(f"{prefix}: 'steps' must be a list of objects")
        clean_steps = []
        for s_idx, st in enumerate(raw_steps):
            if not isinstance(st, dict):
                raise ValueError(f"{prefix}: steps[{s_idx}] must be an object")
            clean_steps.append({
                "action": str(st.get("action") or ""),
                "test_data": str(st.get("test_data") or ""),
                "expected": str(st.get("expected") or ""),
            })

    raw_priority = str(item.get("priority") or "normal").strip().lower()
    if raw_priority not in ("critical", "high", "normal", "low"):
        raise ValueError(
            f"{prefix}: 'priority' must be one of critical, high, normal, low (got '{raw_priority}')"
        )

    raw_tags = item.get("tags")
    clean_tags: Optional[list[str]] = None
    if raw_tags is not None:
        if isinstance(raw_tags, str):
            raw_list = raw_tags.split(",")
        elif isinstance(raw_tags, list):
            raw_list = raw_tags
        else:
            raise ValueError(f"{prefix}: 'tags' must be a list of strings or comma-separated string")
        clean_tags = []
        seen: set[str] = set()
        for t in raw_list:
            ts = str(t or "").strip().lower()
            if ts and ts not in seen:
                seen.add(ts)
                clean_tags.append(ts)

    return {
        "code": code,
        "title": title,
        "module": module,
        "description": str(item.get("description") or ""),
        "priority": raw_priority,
        "tags": clean_tags,
        "pytest_path": pytest_path,
        "vars": clean_vars,
        "steps": clean_steps,
    }


def cmd_list() -> int:
    ws = db.resolve_workspace()
    con = db.get_connection()
    try:
        rows = con.execute(
            "SELECT tc.code, tc.title, tc.module, tc.priority, tc.tags, tc.status, td.value "
            "FROM test_cases tc "
            "LEFT JOIN test_data td "
            "  ON td.tc_id = tc.id AND td.key = 'pytest_path' AND td.workspace_id = tc.workspace_id "
            "WHERE tc.workspace_id = ? "
            "ORDER BY tc.module ASC, tc.code ASC",
            (ws,),
        ).fetchall()
    finally:
        con.close()

    def _decode_tags(raw_tags: Optional[str]) -> list[str]:
        if not raw_tags:
            return []
        try:
            parsed = json.loads(raw_tags)
            return [str(t) for t in parsed] if isinstance(parsed, list) else []
        except (json.JSONDecodeError, TypeError):
            return []

    items = [
        {
            "code": code,
            "title": title or "",
            "module": module or "",
            "priority": priority or "normal",
            "tags": _decode_tags(raw_tags),
            "status": status or "draft",
            "pytest_path": _decode_pytest_path(raw_path),
        }
        for code, title, module, priority, raw_tags, status, raw_path in rows
    ]
    _emit({"ok": True, "workspace_id": ws, "count": len(items), "test_cases": items})
    return 0


def cmd_draft(raw_json: Optional[str], file_path: Optional[str]) -> int:
    ws = db.resolve_workspace()
    if bool(raw_json) == bool(file_path):
        _emit({"ok": False, "error": "Provide exactly one of --json or --file"}, err=True)
        return 1

    try:
        if file_path == "-":
            text = sys.stdin.read()
        elif file_path:
            text = Path(file_path).read_text(encoding="utf-8")
        else:
            text = raw_json or ""
        payload = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        _emit({"ok": False, "error": f"Invalid JSON input: {exc}"}, err=True)
        return 1

    items = payload if isinstance(payload, list) else [payload]
    if not items:
        _emit({"ok": False, "error": "Draft payload list cannot be empty"}, err=True)
        return 1

    # All-or-nothing validation before any DB writes.
    try:
        validated = [_validate_draft_item(it, idx, ws) for idx, it in enumerate(items)]
    except ValueError as exc:
        _emit({"ok": False, "error": str(exc)}, err=True)
        return 1

    registered = []
    for it in validated:
        res = db.register_test_case(
            code=it["code"],
            title=it["title"],
            module=it["module"],
            steps=it["steps"],
            vars=it["vars"],
            pytest_path=it["pytest_path"],
            status="draft",  # Always forced to draft regardless of input payload.
            description=it["description"],
            priority=it["priority"],
            tags=it["tags"],
            workspace_id=ws,
        )
        res["vars_count"] = len(it["vars"]) if it["vars"] else 0
        res["steps_count"] = len(it["steps"]) if it["steps"] else 0
        registered.append(res)

    _emit({"ok": True, "workspace_id": ws, "registered": registered})
    return 0


def cmd_approve(codes: list[str]) -> int:
    ws = db.resolve_workspace()
    approved = []
    missing = []
    for raw_code in codes:
        code = str(raw_code or "").strip()
        if not code:
            continue
        try:
            approved.append(db.approve_test_case(code, workspace_id=ws))
        except ValueError as exc:
            missing.append({"code": code, "error": str(exc)})

    if missing:
        _emit(
            {
                "ok": False,
                "workspace_id": ws,
                "approved": approved,
                "missing": missing,
                "error": f"{len(missing)} test case(s) not found in workspace '{ws}'",
            },
            err=True,
        )
        return 1

    _emit({"ok": True, "workspace_id": ws, "approved": approved})
    return 0


def cmd_reject(codes: list[str]) -> int:
    ws = db.resolve_workspace()
    rejected = []
    errors = []
    for raw_code in codes:
        code = str(raw_code or "").strip()
        if not code:
            continue
        try:
            rejected.append(db.reject_test_case(code, workspace_id=ws))
        except (ValueError, PermissionError) as exc:
            errors.append({"code": code, "error": str(exc)})

    if errors:
        _emit(
            {
                "ok": False,
                "workspace_id": ws,
                "rejected": rejected,
                "errors": errors,
                "error": f"{len(errors)} test case(s) could not be rejected",
            },
            err=True,
        )
        return 1

    _emit({"ok": True, "workspace_id": ws, "rejected": rejected})
    return 0


def cmd_note_add(summary: str, category: str, module: str, code: str) -> int:
    ws = db.resolve_workspace()
    try:
        note = db.add_qa_note(
            summary=summary,
            module=module,
            tc_code=code,
            category=category,
            workspace_id=ws,
        )
    except ValueError as exc:
        _emit({"ok": False, "error": str(exc)}, err=True)
        return 1
    _emit({"ok": True, "note": note})
    return 0


def cmd_note_list(status: Optional[str], category: Optional[str], limit: int) -> int:
    ws = db.resolve_workspace()
    try:
        notes = db.list_qa_notes(
            status=status,
            category=category,
            limit=limit,
            workspace_id=ws,
        )
    except ValueError as exc:
        _emit({"ok": False, "error": str(exc)}, err=True)
        return 1
    _emit({"ok": True, "workspace_id": ws, "count": len(notes), "notes": notes})
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa_harness.tc_cli",
        description="Structured CLI for workspace-isolated TC listing, drafting, and approval.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="List test cases in the active workspace.")

    p_draft = sub.add_parser("draft", help="Register one or more draft test cases.")
    p_draft.add_argument("--json", dest="raw_json", default=None, help="JSON object or list.")
    p_draft.add_argument("--file", dest="file_path", default=None, help="Path to JSON file, or '-' for stdin.")

    p_approve = sub.add_parser("approve", help="Approve draft test cases into active status.")
    p_approve.add_argument("codes", nargs="+", help="One or more TC codes in active workspace.")

    p_reject = sub.add_parser("reject", help="Reject and remove draft test cases.")
    p_reject.add_argument("codes", nargs="+", help="One or more draft TC codes in active workspace.")

    p_note = sub.add_parser("note", help="Manage workspace-scoped QA notes (bugs / lessons / notes).")
    note_sub = p_note.add_subparsers(dest="note_command", required=True)
    p_note_add = note_sub.add_parser("add", help="Add a QA note to the active workspace.")
    p_note_add.add_argument("--summary", required=True, help="Concise bug, lesson, or note summary.")
    p_note_add.add_argument("--category", default="lesson", choices=("bug", "lesson", "note"))
    p_note_add.add_argument("--module", default="", help="Optional application/module name.")
    p_note_add.add_argument("--code", default="", help="Optional related TC code.")

    p_note_list = note_sub.add_parser("list", help="List QA notes in the active workspace.")
    p_note_list.add_argument("--status", default=None, choices=("open", "resolved"))
    p_note_list.add_argument("--category", default=None, choices=("bug", "lesson", "note"))
    p_note_list.add_argument("--limit", type=int, default=20)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        return code

    if args.command == "list":
        return cmd_list()
    if args.command == "draft":
        return cmd_draft(args.raw_json, args.file_path)
    if args.command == "approve":
        return cmd_approve(args.codes)
    if args.command == "reject":
        return cmd_reject(args.codes)
    if args.command == "note":
        if args.note_command == "add":
            return cmd_note_add(args.summary, args.category, args.module, args.code)
        if args.note_command == "list":
            return cmd_note_list(args.status, args.category, args.limit)
    return 1


if __name__ == "__main__":
    sys.exit(main())
