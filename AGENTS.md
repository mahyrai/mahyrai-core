# mahyrAI Core — Agent Pre-Flight Checklist

Every agent session working in `mahyrai-core` MUST follow these 4 rules before and after any task:

1. **Branch First (Never Edit `master`):**
   - Run `git branch` before editing any file.
   - If on `master`, create a dedicated branch (`feat/...`, `fix/...`, or `docs/...`) first.
2. **Read the Tracker Before Editing:**
   - Read `docs/tracker/HANDOFF.md`, `docs/tracker/LESSONS.md`, `docs/tracker/FEATURES.md`, and `docs/tracker/PROGRESS.md` before changing code or tests.
3. **Mandatory TC Workflow & Confirmation Gate (All Tiers):**
   - When a user requests a test case, write and run it directly via `sh run_tc.sh` — **only stop for explicit user confirmation** on sensitive/irreversible actions (payments/financial transactions, real OTP/SMS/email blasts, destructive deletes, or production mutations).
   - Once PASSED, inspect `data/testcases.db` under `db.resolve_workspace()`: reuse the existing Application (`module`) and Journey (`pytest_path`) if present, or create them if missing (see `docs/NAMING_CONVENTION.md` & `.gemini/skills/mahyra-qa-conventions/SKILL.md`).
   - Use `tests/web_helpers.py`, `tests/api_helpers.py`, and `tests/evidence.py` (`snap`, `snap_val`).
4. **Update the Tracker Before Committing:**
   - Log every minor or major change in `docs/tracker/PROGRESS.md` and `docs/tracker/HANDOFF.md` (and pitfalls in `LESSONS.md`, feature status in `FEATURES.md`) with a `YYYY-MM-DD HH:MM WIB` timestamp and category prefix (`[SETUP]`, `[UI]`, `[AI]`, `[TEST]`, `[FIX]`, `[HYGIENE]`, `[PROCESS]`).
