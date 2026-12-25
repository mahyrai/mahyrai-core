"""Core QA Harness — product-facing prompts, workspace context, guard, isolation, and run diagnostics."""
from qa_harness.guard import check_run_permission
from qa_harness.isolation import prepare_workspace_cwd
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
    "prepare_workspace_cwd",
]
