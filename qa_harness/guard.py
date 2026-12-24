"""Draft-gate and workspace isolation guard invoked before pytest runs.

Exit 0 = allowed, 3 = blocked. Manual developer bypass: MAHYRAI_SKIP_GUARD=1.
"""
from __future__ import annotations

import os
import sys
from typing import Optional

import db


def check_run_permission(target: str, workspace_id: Optional[str] = None) -> tuple[bool, str]:
    """Return (allowed, error_message) for running target test file in workspace."""
    return db.run_permission(target, workspace_id=workspace_id)


def main(argv: Optional[list[str]] = None) -> int:
    args = sys.argv if argv is None else argv
    if os.environ.get("MAHYRAI_SKIP_GUARD") == "1" or len(args) < 2:
        return 0
    ok, msg = check_run_permission(args[1])
    if not ok:
        print(msg, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
