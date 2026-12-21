# mahyrAI Core — Agent Pre-Flight Checklist

Every agent session working in `mahyrai-core` MUST follow these 4 rules before and after any task:

1. **Branch First (Never Edit `master`):**
   - Run `git branch` before editing any file.
   - If on `master`, create a dedicated branch (`feat/...`, `fix/...`, or `docs/...`) first.
2. **Read the Tracker Before Editing:**
   - Read `docs/tracker/HANDOFF.md`, `docs/tracker/LESSONS.md`, `docs/tracker/FEATURES.md`, and `docs/tracker/PROGRESS.md` before changing code or tests.
3. **Stage 0 Draft Review Gate (Mandatory):**
   - Before writing or running any new Web/Mobile/API test (or fixing an incomplete DB scenario), present the **Draft Rencana Test Case** (Single TC / Multi-TC / Suite, codes, steps, test data, expected result) and **stop for explicit tester approval** (unless the user explicitly writes `"langsung buat & jalankan"`).
   - Use `tests/web_helpers.py`, `tests/api_helpers.py`, and `tests/evidence.py` (`snap`, `snap_val`).
4. **Update the Tracker Before Committing:**
   - Log every minor or major change in `docs/tracker/PROGRESS.md` and `docs/tracker/HANDOFF.md` (and pitfalls in `LESSONS.md`, feature status in `FEATURES.md`) with a `YYYY-MM-DD HH:MM WIB` timestamp and category prefix (`[SETUP]`, `[UI]`, `[AI]`, `[TEST]`, `[FIX]`, `[HYGIENE]`, `[PROCESS]`).
