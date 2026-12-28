"""Core QA Harness — product-facing prompts, workspace context, guard, isolation, scope guard, and run diagnostics."""
from qa_harness.guard import check_run_permission
from qa_harness.isolation import build_workspace_env, prepare_workspace_cwd
from qa_harness.prompts import (
    QA_HARNESS_CONTEXT,
    build_run_context,
    build_workspace_context,
)
from qa_harness.scope_guard import check_raw_event, check_tool_action

__all__ = [
    "QA_HARNESS_CONTEXT",
    "build_run_context",
    "build_workspace_context",
    "build_workspace_env",
    "check_raw_event",
    "check_run_permission",
    "check_tool_action",
    "prepare_workspace_cwd",
]
