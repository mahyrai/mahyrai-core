"""Thin shim delegating to qa_harness.guard for run_tc.sh compatibility."""
import sys

from qa_harness.guard import check_run_permission, main

__all__ = ["check_run_permission", "main"]

if __name__ == "__main__":
    sys.exit(main(sys.argv))
