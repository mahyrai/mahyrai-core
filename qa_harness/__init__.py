"""Core QA Harness — product-facing prompts, workspace context, guard, and run diagnostics."""
from qa_harness.guard import check_run_permission
from qa_harness.prompts import (
    QA_HARNESS_CONTEXT,
    build_run_context,
    build_workspace_context,
)

__all__ = [
    "QA_HARNESS_CONTEXT",
    "build_run_context",
    "build_workspace_context",
    "check_run_permission",
]
