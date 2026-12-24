# mahyrAI Core — Agent Pre-Flight Checklist

Every agent session working in `mahyrai-core` MUST follow these 4 rules before and after any task:

1. **Branch First (Never Edit `master`):**
   - Run `git branch` before editing any file.
   - If on `master`, create a dedicated branch (`feat/...`, `fix/...`, or `docs/...`) first.
2. **Read the Tracker Before Editing:**
   - Read `docs/tracker/HANDOFF.md`, `docs/tracker/LESSONS.md`, `docs/tracker/FEATURES.md`, and `docs/tracker/PROGRESS.md` before changing code or tests.
3. **Mandatory TC Workflow & Draft Gate (All Tiers):**
   - When a user requests a test case, **always present the Draft TC list first** (code, `module`, title, steps/expected) and get user confirmation (especially for sensitive/irreversible actions: payments/financial transactions, real OTP/SMS/email blasts, destructive deletes, or production mutations) before writing/running `sh run_tc.sh`.
   - For non-`default` workspaces, place new scripts under `tests/<workspace_id>/` and never silently execute pre-existing `tests/*.py` belonging to `default`.
   - Once PASSED, inspect `test_cases` via `db.get_connection()` under `db.resolve_workspace()`: reuse the existing Application (`module`) and Journey (`pytest_path`) if present, or create them if missing (see `docs/NAMING_CONVENTION.md` & `.gemini/skills/mahyra-qa-conventions/SKILL.md`).
   - Use `tests/web_helpers.py`, `tests/api_helpers.py`, and `tests/evidence.py` (`snap`, `snap_val`).
4. **Update the Tracker Before Committing:**
   - Log every minor or major change in `docs/tracker/PROGRESS.md` and `docs/tracker/HANDOFF.md` (and pitfalls in `LESSONS.md`, feature status in `FEATURES.md`) with a `YYYY-MM-DD HH:MM WIB` timestamp and category prefix (`[SETUP]`, `[UI]`, `[AI]`, `[TEST]`, `[FIX]`, `[HYGIENE]`, `[PROCESS]`).
