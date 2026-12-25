# mahyrAI Core — Engineering Handoff

*Last updated: 2026-12-25 09:14 WIB*

## Current Status
- **Repository:** `git@github.com:mahyrai/mahyrai-core.git`
- **Trackers:** See [FEATURES.md](FEATURES.md) (feature inventory), [PROGRESS.md](PROGRESS.md) (full progress log), and [LESSONS.md](LESSONS.md) (pitfalls & rules).
- **Runtime:** Python 3.14.4 (`.venv/`), FastAPI + Uvicorn (`0.0.0.0:8000`), Playwright Chromium + Google Chrome (`/usr/bin/google-chrome`), `ffmpeg` 8.0.1.
- **Test Baseline:** `unit_tests/test_ai_harness.py` (7/7 passed) + `unit_tests/test_subscription.py` (4/4 passed) + `unit_tests/test_cms.py` (2/2 passed) + `unit_tests/test_auth.py` (3/3 passed) + `unit_tests/test_orchestrator.py` (3/3 passed) + `unit_tests/test_mobile_helpers.py` (5/5 passed) + `unit_tests/test_smtp_ack.py` (3/3 passed) + `tests/test_dummy_db.py` (6/6 passed).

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
| 2026-12-22 02:02 | `[UI]` | Fixed `.rl-ts` timestamp wrapping (`flex: none; white-space: nowrap; min-width: 58px`) and separated `tests/...::...` headers & `PASSED[evidence]` lines in `dashboard/static/runner.html`. |
| 2026-12-22 02:04 | `[SETUP]` | Added `dev` / `staging` / `production` environment schema (`config/environments.py`, `.env.*.example`, `run_server.sh`, isolated DB/runs paths, `#envBadge` in `index.html` & `runner.html`, `unit_tests/test_environments.py` 2/2). |
| 2026-12-22 02:08 | `[TEST]` | Added `tests/mobile_helpers.py` (Appium waits, safe taps, obstacle dismissal, scroll, `log_tc`, `load_capabilities`) and `unit_tests/test_mobile_helpers.py` (`5/5` passed). |
| 2026-12-22 02:11 | `[UI]` | Added mobile responsive `#modRail` floating drawer + `#modMobileToggle` button and vertical split-view stacking at `<= 880px` in `dashboard/static/index.html`. |
| 2026-12-22 02:15 | `[UI]` | Env-gated `Test Send ACK` to `development` only, added `Add SMTP` (`Save` + `Send ACK by mahyrAI`) & `Email Tujuan ACK` modals in `runner.html`, plus `workspace_smtp` in `db.py` and `/api/smtp` + `smtp_mode` in `app.py` (`unit_tests/test_smtp_ack.py` 2/2). |
| 2026-12-22 02:19 | `[FIX]` | Fixed `POST /api/runs` 403 blocker on `superadmin` / Free tier when running SauceDemo with default `vars`, and moved `_run_test_data()` before `rdir.mkdir()` so rejected runs never leave empty run directories (`app.py`). |
| 2026-12-22 02:23 | `[UI]` | Showed clear tier-restriction message (`HTML Report & Evidence tidak tersedia di tier ini` + `detail`) on HTTP `403` in `runner.html` instead of generic `Gagal memuat report` error. |
| 2026-12-22 02:26 | `[UI]` | Hid `#dataSection` in `loadDataBox()` when viewing a Shared Run (`?run=...`) in `dashboard/static/runner.html`. |
| 2026-12-22 02:29 | `[FIX]` | Read `#devPickBtn > span:first-child` in `sendEmailAck()` and stripped `.dev-pick-menu` from `standaloneHtml` so Device shows `Chrome (Web)` instead of full dropdown text (`runner.html`). |
| 2026-12-22 02:32 | `[UI]` | Replaced `display:flex` header card in `sendEmailAck()` with a `<table>` layout + `display:inline-block` pill so the `PASSED` badge aligns cleanly in Gmail as well as Outlook (`runner.html`). |
| 2026-12-22 02:06 | `[FIX]` | Fixed `tests/test_donor_rscm_admin_login.py` (`TC_DONOR_01`, `TC_DONOR_02`) by waiting for `networkidle` before clicking `Masuk` and waiting for dashboard/error state (`6/6` passed via `sh run_tc.sh web`). |
| 2026-12-22 02:35 | `[PROCESS]` | Enforced Draft TC first gate, `tests/<workspace_id>/` script isolation, and `db.get_connection()` + `test_cases` usage in `dashboard/ai_harness.py`, `AGENTS.md`, and `.gemini/skills/mahyra-qa-conventions/SKILL.md` (`unit_tests/`: `44 passed`). |
| 2026-12-22 02:37 | `[FIX]` | Recreated `dashboard/runs/dev` and hardened `start_run()` / `list_runs()` in `dashboard/app.py` with `mkdir(parents=True, exist_ok=True)` and `RUNS.exists()` so missing `runs/<env>` never causes HTTP 500 (`unit_tests/`: `44 passed`). |
| 2026-12-22 02:39 | `[FIX]` | Applied `secrets_crypto.decrypt_var()` on `req.vars` in `_run_test_data()` (`dashboard/app.py`), restarted staging on `:8001`, and seeded `admin@mahyrai.local` (`superadmin`) in production DB (`data/testcases.db`). |
| 2026-12-22 02:42 | `[FIX]` | Added server-side Draft-gate & workspace isolation (`db.register_test_case`, `db.approve_test_case`, `db.run_permission`, `workspace_guard.py`, `run_tc.sh`), removed N+1 scenario fetches in `index.html`, and added `/api/scenarios/version` auto-refresh (`unit_tests/`: `46 passed`). |
| 2026-12-22 02:45 | `[FIX]` | Isolated `_passed_tc_paths()`, `_last_run_by_file()`, and `ios_pytest_path` fallback per `workspace_id` in `dashboard/app.py` (`unit_tests/`: `47 passed`). |
| 2026-12-22 02:48 | `[HYGIENE]` | Removed legacy carrier/product strings from `app.py`, `index.html`, `runner.html`, and replaced sample phone in `tests/tcdata.py` (`47 passed`). |
| 2026-12-24 20:35 | `[AI]` | Fase 1 Core QA Harness: separated QA-only prompts into `qa_harness/prompts.py` (`QA_HARNESS_CONTEXT`, `build_workspace_context()`, `build_run_context()`), wired `dashboard/ai_harness.py` to `qa_harness`, and fixed `generate_title()` to accept `runs_dir` per environment (`unit_tests/`: `51 passed`). |
| 2026-12-24 20:42 | `[AI]` | Fase 2 Core QA Harness: added `qa_harness/tc_cli.py` (`list`/`draft`/`approve` with hard validation), consolidated `qa_harness/guard.py` (`workspace_guard.py` shim), synced `QA_HARNESS_CONTEXT` (`1060` chars), and added `unit_tests/test_qa_harness_phase2.py` (`unit_tests/`: `54 passed`). |
| 2026-12-24 20:45 | `[UI]` | Fase 3 Core QA Harness: added workspace-isolated `POST /api/scenarios/{code}/approve` in `dashboard/app.py`, `DRAFT` badge + `Approve` button in `dashboard/static/index.html`, and `unit_tests/test_qa_harness_phase3.py` (`unit_tests/`: `56 passed`). |
| 2026-12-24 20:58 | `[UI]` | Added auto-open `SCENARIO` split pane for pending/new Draft TCs, `N draft` badges in `APPLICATION` rail, and `Approve All Drafts (N)` footer button in `dashboard/static/index.html` (`unit_tests/`: `56 passed`). |
| 2026-12-24 21:02 | `[UI]` | Added 3-way Draft TC review (`Approve | Revise | Reject`), `db.reject_test_case()`, `DELETE /api/scenarios/{code}`, and `Reject All (N)` button (`unit_tests/`: `57 passed`). |
| 2026-12-24 21:06 | `[FIX]` | Added `script_exists` gating (`NO SCRIPT` + `Generate` button) in `app.py` / `index.html` and auto-triggered Mahyra AI to generate & run scripts after approving TCs without scripts (`unit_tests/`: `58 passed`). |
| 2026-12-24 21:10 | `[FIX]` | Upgraded `script_exists` to function-level `_pytest_target_exists()` so sibling TCs sharing a `.py` file keep `NO SCRIPT` + `Generate` until their own `::test_func` exists (`unit_tests/`: `58 passed`). |
| 2026-12-24 21:13 | `[TEST]` | Added `open_web_page(p, tc_code)` auto-video MP4 helper in `tests/web_helpers.py` and referenced it in `qa_harness/prompts.py` (`1082` chars, `unit_tests/`: `59 passed`). |
| 2026-12-24 21:16 | `[FIX]` | Made MP4 video recording automatic inside `launch_web_browser()` (`_AutoVideoBrowser`/`_AutoVideoContext`) with `MAHYRAI_EVIDENCE_VIDEO` gating and expanded `ffmpeg` lookup (`unit_tests/`: `60 passed`; live run `20261224-211603-cli58779` generated `test_login_locked_out.mp4`). |
| 2026-12-24 21:22 | `[UI]` | Added `+ Add TC` modal (`Save Draft` & `Save & Generate Script`) in `dashboard/static/index.html` and validated `POST /api/scenarios` endpoint in `dashboard/app.py` (`unit_tests/`: `61 passed`). |
| 2026-12-24 21:26 | `[AI]` | Added `qa_harness.tc_cli reject <CODE...>` and trimmed `QA_HARNESS_CONTEXT` to `991` chars (`unit_tests/`: `62 passed`). |
| 2026-12-24 21:33 | `[UI]` | Added `Generate All (N)` footer button in `dashboard/static/index.html` for active TCs missing scripts (`unit_tests/`: `62 passed`). |
| 2026-12-24 22:01 | `[FIX]` | Enforced `::test_<func>` node IDs for single TCs in `qa_harness/tc_cli.py` and `POST /api/scenarios` (`unit_tests/`: `62 passed`). |
| 2026-12-24 22:06 | `[AI]` | Wired `priority` & QA `tags` (`smoke`, `regression`, `sanity`, `negative`, `critical`) across `db.py`, `tc_cli.py`, `prompts.py`, `app.py`, and `index.html` (`unit_tests/`: `62 passed`). |
| 2026-12-24 22:13 | `[FIX]` | Made `pytest_path` required in `tc_cli.py draft` and enforced `::test_<func>` in `db.register_test_case()` to close direct-DB bypass (`unit_tests/`: `62 passed`). |
| 2026-12-24 22:27 | `[UI]` | Fixed overlapping inline test run report cards in `dashboard/static/index.html` with a 2-row responsive layout (`unit_tests/`: `62 passed`). |
| 2026-12-24 22:30 | `[UI]` | Fixed `.axis-foot .btn` CSS specificity overriding `.btn.ghost` (`+ Add TC`, `Reject All`, `× Close`) in `dashboard/static/index.html` (`unit_tests/`: `62 passed`). |
| 2026-12-24 22:36 | `[UI]` | Aligned run card test path with `PASSED`/`FAILED` pill, removed `ACTION` header text, and moved `Close` icon into the top table header (`dashboard/static/index.html`, `unit_tests/`: `62 passed`). |
| 2026-12-24 22:40 | `[UI]` | Moved TC badges/tags into `.tc-meta-row` beneath the title and centered `#` `.col-num` column (`dashboard/static/index.html`, `unit_tests/`: `62 passed`). |
| 2026-12-24 22:42 | `[UI]` | Fixed `N DRAFT` badge wrapping and column alignment in the `APPLICATION` rail (`dashboard/static/index.html`, `unit_tests/`: `62 passed`). |
| 2026-12-24 23:24 | `[UI]` | Unified `#addTcModal` typography & 28×28 SVG close button, added text-only **Command** field & multi-file **Attach Media** (images/video/PRD/BRD, 50 MB default), persisted `attachments` in `test_data`, and forwarded stored attachments/command to Mahyra AI (`unit_tests/`: `62 passed`). |
| 2026-12-24 23:40 | `[UI]` | Unified `#addTcModal` CSS (custom select chevron, `34px` matching row controls, aligned dropbox, consistent placeholder colors, and footer button hierarchy; `unit_tests/`: `62 passed`). |
| 2026-12-25 00:20 | `[FIX]` | Simplified `#addTcModal` to single `Save` button (user clicks `Generate` manually), generated `::test_<code>` from TC code, included explicit `pytest_path` targets in `triggerAiGenerateScript()`, and synced `SD-INV-06` in `dev` DB (`unit_tests/`: `62 passed`). |
| 2026-12-25 00:30 | `[TEST]` | Added Layer 1 resilience tests in `unit_tests/test_add_tc_resilience.py` (multi-format upload, bad ext/oversize/tier-403 guards, cross-workspace command/attachment isolation + basename sanitization, per-function `script_exists` detection; `unit_tests/`: `66 passed in 0.75s`). |
| 2026-12-25 00:40 | `[TEST]` | Added zero-AI-token Playwright self-E2E suite in `self_tests/` (`conftest.py` with `channel="chrome"` + auto-cleanup, `test_mahyrai_self_e2e.py` with 5 E2E scenarios against `dev` `:8000`; `self_tests/`: `5 passed in 10.05s`, `unit_tests/`: `66 passed in 0.76s`). |
| 2026-12-25 01:27 | `[FIX]` | Fixed `qa_harness/tc_cli.py` so `test_vars` is accepted as an alias for `vars` (rejects both together, keeps no-underscore validation) and `draft` returns `vars_count`/`steps_count`; added unit test in `unit_tests/test_qa_harness_phase2.py` (`unit_tests/`: `67 passed in 0.75s`). |
| 2026-12-25 01:38 | `[FIX]` | Added `secrets_crypto.mask_vars()` and masked sensitive keys in `dashboard/app.py` (`_run_thread`, `start_run`, `_load_meta`) while preserving decrypted runtime `TC_VARS`; scrubbed 5 existing `dashboard/runs/dev/*/meta.json` files and added test in `unit_tests/test_security_hardening.py` (`unit_tests/`: `68 passed in 0.82s`). |
| 2026-12-25 01:48 | `[UI]` | Unified middle suite header background (`var(--surface)`) with `APPLICATION` & `CHAT`, replaced `#`/`SCENARIO` headers with dynamic active `Application / Journey` label (`dashboard/static/index.html`, `unit_tests/`: `68 passed in 0.75s`, `self_tests/`: `5 passed in 12.24s`). |
| 2026-12-25 01:52 | `[HYGIENE]` | Removed dead legacy UI sections/route and replaced hardcoded fallback SMTP email with env-driven `SMTP_USER`/`SMTP_DEFAULT_TO` (`dashboard/app.py`, `dashboard/static/index.html`, `unit_tests/test_security_hardening.py`, `unit_tests/test_smtp_ack.py`; `unit_tests/`: `68 passed in 0.78s`, `self_tests/`: `5 passed in 16.24s`). |
| 2026-12-25 01:55 | `[UI]` | Aligned `.btn.ghost` to `font-weight: 600`, added `#logoutBtn:hover` danger styling, and added sign-out confirmation dialog in `dashboard/static/index.html` and `dashboard/static/admin.html` (`unit_tests/`: `68 passed in 0.76s`, `self_tests/`: `5 passed in 11.07s`). |
| 2026-12-25 01:58 | `[UI]` | Right-aligned suite footer action buttons (`+ Add TC`, `Approve All`, `Reject All`, `Generate All`) via `.axis-foot-actions` in `dashboard/static/index.html` (`unit_tests/`: `68 passed in 0.77s`, `self_tests/`: `5 passed in 15.70s`). |
| 2026-12-25 02:03 | `[UI]` | Replaced native logout `confirm()` with custom styled `#logoutBackdrop` confirmation modal (click-outside/`Escape` close, `Signing out…` state) in `dashboard/static/index.html` and `dashboard/static/admin.html` (`unit_tests/`: `68 passed in 0.81s`, `self_tests/`: `5 passed in 10.68s`). |
| 2026-12-25 02:05 | `[UI]` | Added frosted backdrop blur (`rgba(0,0,0,.42)` + `backdrop-filter: blur(4px)`) to `.addtc-backdrop` and `.confirm-backdrop` in `dashboard/static/index.html` and `dashboard/static/admin.html` (`unit_tests/`: `68 passed in 0.76s`). |
| 2026-12-25 02:15 | `[SETUP]` | Added Stage 1 GitHub Actions CI (`.github/workflows/ci.yml`: `unit-and-hygiene` + `self-e2e`) and `SELF_E2E_BROWSER_CHANNEL` env override in `self_tests/conftest.py` (`unit_tests/`: `68 passed in 0.75s`, `self_tests/`: `5 passed in 29.69s`). |
| 2026-12-25 02:29 | `[FIX]` | Made `test_01_login_and_dashboard_layout` (`self_tests/test_mahyrai_self_e2e.py`) self-contained on fresh empty CI DBs via temporary `SELF-E2E-LAYOUT-01` seed (`self_tests/`: `5 passed in 16.61s`). |
| 2026-12-25 02:36 | `[SETUP]` | Upgraded `.github/workflows/ci.yml` to `actions/checkout@v7` & `actions/setup-python@v7` (Node.js 24) and added `workflow_dispatch`. |
| 2026-12-25 02:45 | `[UI]` | Added Super-User CI/CD Dashboard in `/admin#cicd` (`dashboard/ci_client.py`, `GET /api/admin/ci/runs`, `POST /api/admin/ci/dispatch`, `dashboard/static/admin.html`, `unit_tests/test_admin_ci.py`; `unit_tests/`: `71 passed in 0.79s`, `self_tests/`: `5 passed in 24.68s`). |
| 2026-12-25 02:50 | `[UI]` | Added visual Pipeline Stage Flow, Steps Timeline, and live Unit/E2E Test Results Inspector (`GET /api/admin/ci/jobs/{job_id}/logs`, `parse_pytest_log`, `All`/`Failed`/`Passed`/`Raw Log`) in `/admin#cicd` (`unit_tests/`: `72 passed in 0.80s`, live smoke-test: `68/68` unit & `5/5` E2E parsed). |
| 2026-12-25 02:55 | `[UI]` | Replaced `JOBS` pills with compact horizontal `PIPELINE` stepper (`Syntax → Hygiene → Unit → E2E`, green `✓` / red `✕` circles) and single-line `.pill` in `dashboard/static/admin.html` (`unit_tests/`: `72 passed in 0.78s`). |
| 2026-12-25 02:59 | `[UI]` | Converted static `#ciPipelineCard` into floating hover/click popover (`#ciFloatPop`) anchored to pipeline nodes with step chips, cached pytest results, and filters in `dashboard/static/admin.html` (`unit_tests/`: `72 passed in 0.75s`). |
| 2026-12-25 03:03 | `[UI]` | Scoped `#ciFloatPop` strictly per pipeline node (`Syntax`/`Hygiene` check summary + `step_snippets`, `Unit` → `unit_tests/*`, `E2E` → `self_tests/*`) in `dashboard/ci_client.py` and `dashboard/static/admin.html` (`unit_tests/`: `72 passed in 0.78s`). |
| 2026-12-25 08:47 | `[SETUP]` | Added `Lint` (`ruff`) and `Security` (secret scan + `pip-audit`) stages to `.github/workflows/ci.yml` and wired `lint`/`security` nodes & snippets into `/admin#cicd` (`unit_tests/`: `72 passed in 0.83s`). |
| 2026-12-25 09:02 | `[SETUP]` | Added `Dockerfile`, `build-check` CI stage, manual `deploy-staging.yml` workflow, `POST /api/admin/ci/deploy-staging`, and **`Deploy Staging`** button with frosted confirmation modal in `/admin#cicd` (`unit_tests/`: `73 passed in 0.79s`). |
| 2026-12-25 09:07 | `[FIX]` | Added missing `from pathlib import Path` import in `dashboard/cms.py` caught by `Lint check (ruff)` CI stage (`F821`). |
| 2026-12-25 09:14 | `[UI]` | Rendered all 7 fixed CI stages (`Syntax → Hygiene → Lint → Security → Unit → E2E → Build`) and 2 Deploy Staging stages (`Build → Smoke`) with 4-state colors (gray `○`, yellow `●`, green `✓`, red `✕`) in `dashboard/static/admin.html` (`unit_tests/`: `73 passed in 0.80s`). |
