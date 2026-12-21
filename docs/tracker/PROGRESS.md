# mahyrAI Core — Progress Log

*Last updated: 2026-12-22 01:40 WIB*

Chronological log of all milestones, features, fixes, and process updates in `mahyrai-core`.

## 2026-12-21
| Time (WIB) | Prefix | Commit / Ref | Summary |
|---|---|---|---|
| 19:51 | `[SETUP]` | `4ff74b8` | Initialized `mahyrai-core` repository from `mahyrai-app-clean.zip` (FastAPI dashboard, SQLite `db.py`, Playwright/Appium/pytest suites, `ai_harness.py`). |
| 19:59 | `[UI]` | `10f68c7` | Updated `dashboard/static/index.html` from latest package. |
| 20:12 | `[HYGIENE]` | `8f1519f` | Tightened `.gitignore` (`.env`, `.DS_Store`, `data/*.db-wal`, `data/*.db-shm`) and kept updated `tests/test_dummy_api.py`. |
| 20:21 | `[UI]` | `c32d9ae` | Added dedicated SQL/DB cylinder icon (`dbBtn`) for `DUMMY-DB-*` / `dummy_db_web` rows in `index.html`. |
| 20:25 | `[UI]` | `0823a43` | Replaced pictographic UI emojis with inline SVGs in `index.html` and `runner.html` for cross-OS rendering. |
| 20:27 | `[UI]` | `7852901` | Displayed main root cause in Troubleshoot with AI header and context chip. |
| 20:29 | `[AI]` | `fd14fd0` | Used failed run root cause for AI tab session title and prompt. |
| 20:32 | `[AI]` | `7484633` | Imported `re` and stripped `[HH:MM:SS]` timestamp / `E ` prefixes from root-cause session titles. |
| 20:33 | `[TEST]` | `56cbfa3` | Defined `log_tc` locally in `tests/test_dummy_db.py`, removing broken `mobile_helpers` import (`6/6` passed). |
| 20:38 | `[PROCESS]` | `63bbf72` | Initialized `docs/tracker/HANDOFF.md` and `docs/tracker/LESSONS.md`. |
| 20:39 | `[PROCESS]` | `6f9814e` | Added detailed WIB timestamps to `HANDOFF.md` and `LESSONS.md`. |
| 20:41 | `[PROCESS]` | `5c0f5f1` | Standardized category prefixes (`[SETUP]`, `[UI]`, `[AI]`, `[TEST]`, `[FIX]`, `[HYGIENE]`, `[PROCESS]`). |
| 20:43 | `[PROCESS]` | `b909554` | Added `AGENTS.md` pre-flight checklist (branch-first, tracker read/write, Stage 0 Draft Review Gate) and updated `HANDOFF.md`. |
| 20:44 | `[PROCESS]` | `096ba98` | Merged `docs/init-tracker` into `master`. |
| 22:22 | `[SETUP]` | host service | Configured `systemd --user` services (`mahyrai-core.service` on `:8000` + `mahyrai-tunnel.service` via `cloudflared`) with `Linger=yes` for remote access. |
| 22:30 | `[PROCESS]` | `docs/feature-progress-trackers` | Added `docs/tracker/FEATURES.md` and `docs/tracker/PROGRESS.md` backfilled with full repo history; updated `AGENTS.md` and `HANDOFF.md`. |
| 22:36 | `[UI]` | `feat/ai-only-tabs` | Removed all non-AI navigation tabs (`Scenarios`, `Config`, and dynamic product tabs) in `dashboard/static/index.html`, making `AI` the sole active tab. |
| 22:39 | `[UI]` | `feat/ai-only-tabs` | Removed `<nav>` tab bar completely (including the `AI` tab button) so `mahyrai` opens directly into the AI CLI / chat & session history workspace. |
| 22:47 | `[AI]` | `feat/token-efficiency` | Slimmed `AI_HARNESS_CONTEXT` (~80% shorter, on-demand helpers), added 0-token `build_session_handoff()` + `POST /api/ai/sessions/{sid}/handoff` + `↻ Handoff` UI button, and added unit tests (`6/6` passed). |
| 22:51 | `[UI]` | `feat/token-meter-ui` | Added `total_tokens` meter badge to sidebar session list (`#aiList`) and persisted `#aiCost` context percentage when reopening past sessions. |
| 22:53 | `[UI]` | `feat/english-ui` | Translated all website AI CLI UI text, buttons, placeholders, statuses, and toasts to English (keeping Bahasa Indonesia only in user session history/prompts) and set English default in `AI_HARNESS_CONTEXT`. |
| 22:55 | `[UI]` | `feat/english-ui` | Styled `.list .empty` (`No sessions yet.`) centered and grey (`var(--faint)`) in `dashboard/static/index.html`. |
| 22:58 | `[FIX]` | `feat/english-ui` | Fixed `AGY_BIN` lookup (`~/.gemini/bin/agy` fallback) + `OSError` guard in `run_session()` so missing binary never leaves sessions stuck in `running`; added `~/.gemini/bin` to `mahyrai-core.service` `PATH`. |
| 23:01 | `[UI]` | `feat/english-ui` | Branded assistant identity as **Mahyra** in `dashboard/static/index.html` and `AI_HARNESS_CONTEXT`. |
| 23:10 | `[AI]` | `feat/subscription-tiers` | Added subscription tier & token quota guard (`subscriptions` table in `db.py`, `dashboard/subscription.py`, `GET/PUT /api/subscription`, server-side enforcement in `app.py`, token accounting in `ai_harness.py`, `#aiTierBadge` & model tier locks in `index.html`, plus `unit_tests/test_subscription.py`). |
| 23:16 | `[UI]` | `feat/superuser-cms` | Added Super-User CMS Master Dashboard (`/admin` + `/api/admin/*`, `dashboard/cms.py`, `cms_models` & `cms_settings` in `db.py`) for live management of workspaces/quotas, model registry, system prompt, and global sessions, plus `unit_tests/test_cms.py`. |
| 23:21 | `[UI]` | `feat/chat-run-report-card` | Added inline Test Run & HTML Report cards in Mahyra chat (`_collect_turn_runs()` in `ai_harness.py`, report/runner card in `index.html`, live `#aiTierBadge` refresh, and `test_collect_turn_runs` unit test). |
| 23:22 | `[UI]` | `feat/chat-run-report-card` | Matched `admin.html` visual tone (teal `--brand`, `Inter` + `JetBrains Mono`, glass header, and synced `mahyrai_theme` light/dark toggle) with the main Mahyra CLI. |
| 23:28 | `[AI]` | `feat/workspace-auth` | Implemented `CORE-03` Workspace Access Key auth (`MAHYRAI_REQUIRE_AUTH=1`) & Super-User Admin Key guard (`MAHYRAI_ADMIN_KEY`) via `dashboard/auth.py`, request-scoped `resolve_workspace()` ContextVar in `db.py`, middleware + `/api/auth/*` + key rotation in `app.py` / `admin.html`, and `unit_tests/test_auth.py` (`2/2`). |
| 23:40 | `[UI]` | `feat/workspace-auth` | Added smart 4s live auto-refresh in `dashboard/static/admin.html` (pauses when editing inputs/prompt). |
| 23:45 | `[AI]` | `feat/real-login` | Added real Email/Password login (`/login`, `dashboard/static/login.html`, `users` & `user_sessions` tables in `db.py`, PBKDF2-SHA256 + `mahyrai_session` HttpOnly cookies in `dashboard/auth.py`, Users & Roles CMS in `admin.html`, and `test_real_user_password_login_and_session` in `unit_tests/test_auth.py`). |
| 23:47 | `[UI]` | `feat/real-login` | Added standalone Database Viewer page (`/db`, `dashboard/static/db.html`, `GET /api/admin/db`) linked from `/admin` with 4s live refresh & secret redaction. |
| 23:49 | `[AI]` | `feat/real-login` | Added `bronze` subscription tier (`500k` tokens, `hydrogen-high` + `carbon-*` + `high` effort) across `subscription.py`, `cms.py`, `admin.html`, `index.html`, and `test_bronze_tier_gating_and_limit`. |
| 23:52 | `[FIX]` | `feat/real-login` | Fixed `/login` redirect loop when a non-superadmin user logs in from `?next=/admin` or `?next=/db` (redirects to `/`). |
| 23:54 | `[UI]` | `feat/real-login` | Hid `CMS` button and disabled tier-switch click on `/` for non-superadmin users (`index.html`). |
| 23:56 | `[FIX]` | `feat/real-login` | Fixed dark-mode text color (`--ink` → `--text`) and added scrollable `max-height: 52vh` to `#aiModelList` in `index.html`. |

## 2026-12-22
| Time (WIB) | Prefix | Commit / Ref | Summary |
|---|---|---|---|
| 00:02 | `[AI]` | `feat/real-login` | Updated default tier token quotas to realistic budgets (`Free: 250k`, `Bronze: 2M`, `Pro: 10M`, `Enterprise: 50M`) across `db.py`, `subscription.py`, `cms.py`, `admin.html`, and `test_subscription.py`. |
| 00:18 | `[AI]` | `feat/orchestrator-router` | Added Tier-Aware Task Orchestrator & Role-based Model Router (`dashboard/orchestrator.py`, `POST /api/ai/route-preview`, `model="auto"` in `app.py` & `index.html`, `Model Router Rules` CMS in `admin.html`, and `unit_tests/test_orchestrator.py`). |
| 00:20 | `[UI]` | `feat/orchestrator-router` | Added live Tier × Role effective mapping matrix (`get_effective_matrix()` + `#routesMatrixBody`) inside `/admin` CMS. |
| 00:32 | `[UI]` | `feat/orchestrator-router` | Added left-sidebar `Sessions` | `Suites` switcher (`#aiSuitesList`) in `index.html` so registered test suites appear on the left without restoring a top nav bar. |
| 00:36 | `[UI]` | `feat/orchestrator-router` | Replaced `Sessions | Suites` with a minimizable/maximizable Left Module Rail (`#modRail`) on `/` + standalone 1-URL-per-module page (`/m/{module_name}`, `dashboard/static/module.html`). |
| 00:43 | `[FIX]` | `feat/orchestrator-router` | Updated `AI_HARNESS_CONTEXT` to require `db.resolve_workspace()` + `save_playwright_video()`, moved `donor_rscm_web` TCs to `free-ws`, and fixed `Gagal` → `Failed` in `index.html`. |
| 00:46 | `[UI]` | `feat/orchestrator-router` | Consolidated `AI Sessions` and collapsible `Modules` into 1 unified left sidebar (`260px`) and added active `#wsBadge` in header (`index.html`). |
| 00:48 | `[UI]` | `feat/orchestrator-router` | Added 70/30 split view on module click (`body.split-mod-open`): 70% Scenarios UI on the left, 30% AI Chat on the right, with `☰` floating history drawer. |
| 00:50 | `[UI]` | `feat/orchestrator-router` | Switched left 70% split pane to the dynamic `axis-table` suite view (`#tab-prod_*` with Chrome/Mozilla/DB/API run buttons). |
| 00:52 | `[FIX]` | `feat/orchestrator-router` | Show all module TCs in `SUITES[key].filter` even without `pytest_path`, and backfilled `pytest_path` for `donor_rscm_web` in `free-ws`. |
| 00:55 | `[UI]` | `feat/orchestrator-router` | Generalized `*-SUITE-*` vs Single TC (`::test_func`) rendering in `renderSuiteTable()` and mapped `TC_DONOR_01..06` to individual pytest node IDs. |
| 00:57 | `[FIX]` | `feat/orchestrator-router` | Ensured `#aiSideToggleChat` (`☰`) stays visible and auto-closes the floating history drawer on session select in 70/30 split view. |
| 00:59 | `[FIX]` | `feat/orchestrator-router` | Matched whole-file runs in `GET /api/runs?tests=...::func` so single-TC Runner History displays runs executed at file level. |
| 01:02 | `[FIX]` | `feat/orchestrator-router` | Passed active `ws = resolve_workspace()` into `_run_thread` in `dashboard/app.py` so background dashboard runs preserve the authenticated `workspace_id`. |
| 01:05 | `[FIX]` | `feat/orchestrator-router` | Added Playwright `Page.screenshot()` support to `tests/evidence.py` (`snap`/`snap_val`), enabled MP4 video capture in `tests/test_donor_rscm_admin_login.py`, and populated `test_steps` for `TC_DONOR_01..06`. |
| 01:08 | `[FIX]` | `feat/orchestrator-router` | Captured `output.log` in `run_tc.sh` via `tee` (preserving pytest exit code) and added Expected/Result log line in `test_tc_donor_01_valid_login`. |
| 01:16 | `[TEST]` | `feat/orchestrator-router` | Tightened all 6 `test_donor_rscm_admin_login.py` assertions to match real app DOM/URL/errors (`TOTAL KEGIATAN` + `Logout`, `Email atau password salah.`, `#email`/`#password` HTML5 validation). |
| 01:18 | `[UI]` | `feat/orchestrator-router` | Aligned `#aiSideToggleChat` (`☰`) and wrapped `#tab-ai .card-head` cleanly in 30% split view (`index.html`). |
| 01:20 | `[UI]` | `feat/orchestrator-router` | Stacked `.composer` into 2 clean rows in 30% split view (full-width `#aiPrompt` on top, controls below) in `index.html`. |
| 01:22 | `[UI]` | `feat/orchestrator-router` | Added 2-level Module → Journey tree in left sidebar (`#modRailList`): clicking a module expands journeys downward; clicking a journey opens its 70/30 split view. |
| 01:24 | `[UI]` | `feat/orchestrator-router` | Made both `AI Sessions` and `Modules` full flexible panels in the left sidebar (`#sessHeadToggle` + `#modSecToggle`). |
| 01:26 | `[UI]` | `feat/orchestrator-router` | Matched full 100% height between the 70% module split pane and 30% AI pane, and balanced `AI Sessions` / `Modules` 50/50 height (`index.html`). |
| 01:28 | `[FIX]` | `feat/orchestrator-router` | Forced `flex-direction: row !important` on `body.split-mod-open .layout` so 70/30 split panes always stay side-by-side. |
| 01:30 | `[UI]` | `feat/orchestrator-router` | Restored `#modRail` as a separate full-height side-by-side column (`«`/`»` minimizable) next to `AI Sessions` and `Chat`, keeping the 2-level Module → Journey tree. |
| 01:32 | `[UI]` | `feat/orchestrator-router` | Kept `#modRail` visible in `.layout` during split view (Finder-style 3-column layout: `Modules` | `Suite Table` | `30% AI Chat`). |
| 01:35 | `[UI]` | `feat/orchestrator-router` | Increased `#modRail` module & journey font sizes (`13.5px` / `13px`) to match Scenario typography in `index.html`. |
| 01:38 | `[UI]` | `feat/orchestrator-router` | Fine-tuned `#modRail` font sizes to `12.5px` / `12px` to match `table.axis-table` (`12.5px`) exactly. |
| 01:40 | `[UI]` | `feat/orchestrator-router` | Aligned all 3 column headers (`MODULES`, `SCENARIO`, `CHAT`) to identical `11px` `.card-head h2` typography and `46px` header height in `index.html`. |
| 01:36 | `[AI]` | `feat/orchestrator-router` | Added `moduleLabel()` human-readable formatting (`Web Donor RSCM`), `docs/NAMING_CONVENTION.md`, `.gemini/skills/mahyra-qa-conventions/SKILL.md`, and `AI_HARNESS_CONTEXT` reference. |
| 01:37 | `[FIX]` | `feat/orchestrator-router` | Centered `#modRailToggle` (`»`) and widened collapsed `#modRail` to `44px` so the expand button is no longer clipped when minimized. |
| 01:39 | `[FIX]` | `feat/orchestrator-router` | Updated `isWebRow`/`isApiRow`/`isDbRow` detection in `renderSuiteTable()` to recognize `Web ...` / `API ...` module prefixes so `Web Donor RSCM` renders Chrome & Firefox action buttons instead of Android. |
| 01:41 | `[UI]` | `feat/orchestrator-router` | Styled `#modRail` module & journey items in uppercase `12.5px` matching Scenario table typography (`225px` expanded rail). |
| 01:43 | `[UI]` | `feat/orchestrator-router` | Renamed `#modRail` header from `MODULES` to `APPLICATION` (and empty state to `No applications yet.`) in `index.html`. |
| 01:44 | `[UI]` | `feat/orchestrator-router` | Added vertical/sideways `APPLICATION` label (`.mod-closed-only`) inside collapsed `#modRail` that also expands the rail on click. |
| 01:46 | `[UI]` | `feat/orchestrator-router` | Collapsed `AI SESSIONS` into a matching `48px` vertical rail with sideways `AI SESSIONS` label when burger button is tapped (preserving floating drawer in 30% split & mobile). |
| 01:48 | `[UI]` | `feat/orchestrator-router` | Unified `.side-toggle` buttons (`#modRailToggle`, `#aiSideToggle`, `#aiSideToggleChat`) to identical `28×28` size with `14×14` SVG icons and removed persistent click focus glow. |
| 01:56 | `[PROCESS]` | `feat/mandatory-tc-workflow` | Replaced blanket Stage 0 Draft Review Gate with mandatory auto-run & confirmation-only-for-sensitive-flows + Application/Journey auto-discovery workflow across all tiers (`AGENTS.md`, `SKILL.md`, `NAMING_CONVENTION.md`, `AI_HARNESS_CONTEXT`). |
| 00:27 | `[TEST]` | `feat/orchestrator-router` | Added `tests/test_donor_rscm_admin_login.py` (6/6 passed) for `https://donor.rscm.co.id/admin` login & SHA-256 password log masking. |
