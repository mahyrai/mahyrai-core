# mahyrAI Core — Engineering Handoff

*Last updated: 2026-12-22 01:56 WIB*

## Current Status
- **Repository:** `git@github.com:mahyrai/mahyrai-core.git`
- **Trackers:** See [FEATURES.md](FEATURES.md) (feature inventory), [PROGRESS.md](PROGRESS.md) (full progress log), and [LESSONS.md](LESSONS.md) (pitfalls & rules).
- **Runtime:** Python 3.14.4 (`.venv/`), FastAPI + Uvicorn (`0.0.0.0:8000`), Playwright Chromium + Google Chrome (`/usr/bin/google-chrome`), `ffmpeg` 8.0.1.
- **Test Baseline:** `unit_tests/test_ai_harness.py` (7/7 passed) + `unit_tests/test_subscription.py` (4/4 passed) + `unit_tests/test_cms.py` (2/2 passed) + `unit_tests/test_auth.py` (3/3 passed) + `unit_tests/test_orchestrator.py` (3/3 passed) + `tests/test_dummy_db.py` (6/6 passed).

## Change Log
| Timestamp (WIB) | Prefix | Summary |
|---|---|---|
| 2026-12-21 19:51 | `[SETUP]` | Initialized `mahyrai-core` from `mahyrai-app-clean.zip` (`4ff74b8`, `10f68c7`). |
| 2026-12-21 20:11 | `[HYGIENE]` | Added `.env`, `.DS_Store`, `data/*.db-wal`, `data/*.db-shm` to `.gitignore` (`8f1519f`). |
| 2026-12-21 20:20 | `[UI]` | Added dedicated SQL/DB cylinder icon (`dbBtn`) for `DUMMY-DB-*` / `dummy_db_web` rows (`c32d9ae`). |
| 2026-12-21 20:25 | `[UI]` | Replaced pictographic emojis in `index.html` and `runner.html` with inline SVGs (`0823a43`). |
| 2026-12-21 20:32 | `[AI]` | Extracted failed-run root cause for Troubleshoot header, context chip, and AI session titles (`fd14fd0`, `7484633`). |
| 2026-12-21 20:34 | `[TEST]` | Defined `log_tc` locally in `tests/test_dummy_db.py` removing broken `mobile_helpers` import (`56cbfa3`). |
| 2026-12-21 20:43 | `[PROCESS]` | Added `AGENTS.md` pre-flight checklist (branch-first, tracker read/write, Stage 0 Draft Review gate). |
| 20:44 | `[PROCESS]` | Merged `docs/init-tracker` into `master` (`096ba98`). |
| 22:30 | `[PROCESS]` | Added `FEATURES.md` and `PROGRESS.md` backfilled with full history; updated `AGENTS.md` & `HANDOFF.md`. |
| 22:36 | `[UI]` | Removed all non-AI tabs (`Scenarios`, `Config`, dynamic product tabs) in `index.html`; `AI` is now the only active tab. |
| 22:39 | `[UI]` | Removed `<nav>` tab bar completely (including `AI` tab button) so `index.html` is pure AI CLI + chat session/history. |
| 22:47 | `[AI]` | Slimmed `AI_HARNESS_CONTEXT`, added 0-token `build_session_handoff()` + `/api/ai/sessions/{sid}/handoff` + `↻ Handoff` button in `index.html`. |
| 22:51 | `[UI]` | Added `total_tokens` meter badge in `#aiList` sidebar and preserved `#aiCost` context meter when reopening past sessions. |
| 22:53 | `[UI]` | Translated all website UI copy to English (Bahasa Indonesia kept only for user session history/prompts). |
| 22:55 | `[UI]` | Styled `.list .empty` (`No sessions yet.`) centered and grey (`var(--faint)`) in `index.html`. |
| 22:58 | `[FIX]` | Fixed `AGY_BIN` lookup (`~/.gemini/bin/agy`) + `OSError` guard in `run_session()` and added `~/.gemini/bin` to `mahyrai-core.service` `PATH`. |
| 23:01 | `[UI]` | Branded assistant identity as **Mahyra** in `index.html` and `AI_HARNESS_CONTEXT`. |
| 23:10 | `[AI]` | Added subscription tier & token quota guard (`free` / `pro` / `enterprise`) tested with `agy` (`dashboard/subscription.py`, `db.py`, `app.py`, `index.html`, `unit_tests/test_subscription.py`). |
| 23:16 | `[UI]` | Added Super-User CMS (`/admin`, `dashboard/cms.py`, `dashboard/static/admin.html`, `/api/admin/*`) for workspaces/quotas, model registry, system prompt, and global session monitor (`unit_tests/test_cms.py` 2/2). |
| 23:21 | `[UI]` | Added inline Test Run & HTML Report card in Mahyra chat (`_collect_turn_runs()` in `ai_harness.py`, card UI in `index.html`, `test_collect_turn_runs`). |
| 23:22 | `[UI]` | Unified `admin.html` theme/tone (`#0f7a6b` / `#10b095` teal, `Inter` + `JetBrains Mono`, synced `mahyrai_theme` light/dark toggle) with `index.html`. |
| 23:28 | `[AI]` | Implemented `CORE-03` Workspace Access Key auth & `MAHYRAI_ADMIN_KEY` guard (`dashboard/auth.py`, `db.py` ContextVar, `app.py`, `admin.html`, `index.html`, `unit_tests/test_auth.py` 2/2). |
| 23:40 | `[UI]` | Added smart 4s live auto-refresh in `admin.html` (skips refresh while focused in any input/select/textarea). |
| 23:45 | `[AI]` | Added real `/login` page (`login.html`), PBKDF2-SHA256 `users` & `user_sessions` tables, `mahyrai_session` cookies, and Users & Roles CRUD in `/admin` (`unit_tests/test_auth.py` 3/3). |
| 23:47 | `[UI]` | Added standalone Database Viewer page (`/db`, `dashboard/static/db.html`, `GET /api/admin/db`) linked from `/admin`. |
| 23:49 | `[AI]` | Added `bronze` tier (`500k` tokens, `hydrogen-high`, `carbon-*`, `high` effort) in `subscription.py`, `cms.py`, `admin.html`, `index.html` (`test_subscription.py` 4/4). |
| 23:54 | `[UI]` | Hid `CMS` button & tier-switch click on `/` for non-superadmin users (`index.html`). |
| 2026-12-22 01:52 | `[FEAT]` | Added Tier-aware Orchestrator & Smart Model Router (`Auto`), Finder-style 3-column `APPLICATION` | `SCENARIO` | `CHAT` split UI, `48px` collapsible rails, `docs/NAMING_CONVENTION.md`, `.gemini/skills/mahyra-qa-conventions/SKILL.md`, and Playwright evidence/MP4/log fixes (`tests/test_donor_rscm_admin_login.py` 6/6). |
| 2026-12-22 01:56 | `[PROCESS]` | Recorded mandatory TC workflow across all tiers: auto-run & verify (`sh run_tc.sh`) except sensitive/confirmation flows (payments, real OTP/SMS/email, destructive/prod mutations), then reuse or create Application (`module`) & Journey (`pytest_path`) under `db.resolve_workspace()`. |
| 23:56 | `[FIX]` | Fixed dark-mode `.aimodel-item` text color (`--ink` → `--text`) and added scrollable `max-height: 52vh` on `#aiModelList`. |
| 00:02 | `[AI]` | Updated default tier token quotas (`Free: 250k`, `Bronze: 2M`, `Pro: 10M`, `Enterprise: 50M`). |
| 00:18 | `[AI]` | Added Tier-Aware Orchestrator & Model Router (`dashboard/orchestrator.py`, `Auto (Smart Router)` in `index.html`, `Model Router Rules` in `/admin`, `unit_tests/test_orchestrator.py` 3/3). |
| 00:32 | `[UI]` | Added left-sidebar `Sessions` \| `Suites` switcher (`#aiSuitesList`) in `index.html` so registered test suites appear cleanly on the left side. |
| 00:36 | `[UI]` | Replaced `Sessions \| Suites` with minimizable/maximizable Left Module Rail (`#modRail`) + standalone `/m/{module_name}` page (`module.html`) so 1 URL = 1 module. |
| 00:43 | `[FIX]` | Added `db.resolve_workspace()` & `save_playwright_video()` rules to `AI_HARNESS_CONTEXT`, migrated `donor_rscm_web` to `free-ws`, and fixed `Gagal` → `Failed`. |
| 00:46 | `[UI]` | Unified `AI Sessions` + collapsible `Modules` into 1 left sidebar (`260px`) and added `#wsBadge` in header (`index.html`). |
| 00:48 | `[UI]` | Added 70/30 split view (`body.split-mod-open`) on module click: 70% Scenarios UI left, 30% AI Chat right, floating `☰` history drawer. |
| 00:50 | `[UI]` | Switched left 70% split pane to the dynamic `axis-table` suite view (`#tab-prod_*` with Chrome/Mozilla run buttons). |
| 2026-12-22 00:27 | `[TEST]` | Added `tests/test_donor_rscm_admin_login.py` (`6/6` passed) for `https://donor.rscm.co.id/admin` login with encrypted password logging. |
