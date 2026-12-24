# mahyrAI Core — Feature List

*Last updated: 2026-12-22 02:05 WIB*

## 1. Core Platform & Persistence
| ID | Feature | Location | Status | Notes |
|---|---|---|---|---|
| `CORE-01` | SQLite Test Case & Run DB | `db.py`, `data/testcases.db` | Done | `workspaces`, `test_cases`, `test_data`, `test_steps`, `test_vars`, `test_case_runs` scoped by `workspace_id` (`resolve_workspace()`). |
| `CORE-02` | Config & Global Variables | `config/capabilities.json`, `config/global_variables.json` | Done | Appium/device capabilities and shared runtime variables. |
| `CORE-03` | Real User Login & Workspace Auth | `db.py`, `dashboard/auth.py`, `app.py`, `login.html`, `admin.html` | Done | `/login` (Email/Password PBKDF2-SHA256 + Workspace Key), `mahyrai_session` HttpOnly cookies, role-based `/admin` (`superadmin`), Users & Roles CMS (`unit_tests/test_auth.py` `3/3`). |
| `CORE-04` | Subscription Tiers & Token Quota | `db.py`, `dashboard/subscription.py`, `app.py`, `index.html` | Done | `free` / `bronze` / `pro` / `enterprise` tier gating (models, effort, token quota) enforced server-side & shown in UI (`#aiTierBadge`); unit-tested (`4/4`). |
| `UI-06` | Super-User CMS Master Dashboard | `dashboard/static/admin.html`, `dashboard/cms.py`, `app.py` | Done | `/admin` CMS controlling workspaces/quotas, users/roles, model registry, Mahyra system prompt, and global AI sessions (`unit_tests/test_cms.py` `2/2`). |
| `UI-07` | Standalone Database Viewer | `dashboard/static/db.html`, `app.py` | Done | `/db` (`GET /api/admin/db`) standalone SQLite table & row inspector with 4s live refresh & secret redaction. |
| `UI-08` | Left Module Rail & Module Page | `dashboard/static/index.html`, `module.html`, `app.py` | Done | Minimizable/maximizable Left Module Rail (`#modRail`) on `/` + standalone 1-URL-per-module view (`/m/{module_name}`). |

## 2. Dashboard, Runner & Reporting UI
| ID | Feature | Location | Status | Notes |
|---|---|---|---|---|
| `UI-01` | FastAPI + Uvicorn Server | `dashboard/app.py` | Done | Serves web UI and REST endpoints on port `8000`. |
| `UI-02` | Main Dashboard & Runner UI | `dashboard/static/index.html`, `runner.html`, `lightbox.html` | Done | Pure AI CLI English UI in `index.html` (`<nav>` removed; chat session sidebar & history intact); runner & lightbox intact. |
| `UI-03` | DB/SQL Cylinder Icon Detection | `dashboard/static/index.html` | Done | Dedicated SVG cylinder icon (`dbBtn`) for `DUMMY-DB-*` / `dummy_db_web` rows (`c32d9ae`). |
| `UI-04` | Cross-OS Inline SVG Icons | `dashboard/static/index.html`, `runner.html` | Done | Replaced pictographic Unicode emojis with inline SVGs (`0823a43`). |
| `UI-05` | HTML Run Report Template | `dashboard/report_template.py`, `index.html`, `ai_harness.py` | Done | Generates run reports stored under `dashboard/runs/` with inline `View HTML Report` & `Runner` cards in Mahyra chat. |

## 3. AI Harness & Troubleshooting
| ID | Feature | Location | Status | Notes |
|---|---|---|---|---|
| `AI-01` | AI Harness Core & Sessions | `dashboard/ai_harness.py`, `dashboard/ai/` | Done | Slim on-demand `AI_HARNESS_CONTEXT`, deterministic `generate_title`, `total_tokens` tracking; unit-tested (`6/6` in `unit_tests/test_ai_harness.py`). |
| `AI-03` | Zero-Token Session Handoff & Token Meter | `dashboard/ai_harness.py`, `dashboard/app.py`, `index.html` | Done | `build_session_handoff()` + `POST /api/ai/sessions/{sid}/handoff` + `↻ Handoff` UI button + sidebar/header `total_tokens` meter. |
| `AI-04` | Tier-Aware Orchestrator & Model Router | `dashboard/orchestrator.py`, `app.py`, `index.html`, `admin.html` | Done | `classify_and_slice()` (fast path vs. orchestrated slices), role→LLM routing clamped by tier, `Auto (Smart Router)` UI option, and CMS `Model Router Rules` (`unit_tests/test_orchestrator.py` `3/3`). |
| `AI-02` | Root-Cause Extraction & Session Titles | `dashboard/ai_harness.py`, `dashboard/static/index.html` | Done | Extracts failed-run root cause (stripping `[HH:MM:SS]` & `E ` prefixes) for Troubleshoot header, context chip, and AI tab titles (`7852901`, `fd14fd0`, `7484633`). |

## 4. Test Automation & CLI
| ID | Feature | Location | Status | Notes |
|---|---|---|---|---|
| `TEST-01` | Web Automation (Playwright) | `tests/web_helpers.py`, `tests/test_saucedemo.py` | Done | Chromium / Google Chrome E2E helpers and sample suite. |
| `TEST-02` | API Automation | `tests/api_helpers.py`, `tests/test_dummy_api.py` | Done | REST API test helpers and dummy API suite. |
| `TEST-03` | DB / SQL Testing | `tests/test_dummy_db.py` | Done | SQLite test suite (`6/6` passed; local `log_tc` helper in `56cbfa3`). |
| `TEST-04` | Evidence Capture | `tests/evidence.py` | Done | `snap` and `snap_val` evidence helpers. |
| `TEST-05` | CLI Runner & Run Recorder | `run_tc.sh`, `record_cli_run.py`, `conftest.py` | Done | Executes tests via CLI and records results into `dashboard/runs/` & DB. |
| `TEST-06` | Mobile Automation (Appium) | `requirements.txt`, `config/capabilities.json`, `tests/mobile_helpers.py` | Done | `Appium-Python-Client==5.3.1` installed; `tests/mobile_helpers.py` (`wait_visible`, `wait_clickable`, `tap_if_present`, `dismiss_mobile_obstacles`, `scroll_down`, `hide_keyboard_safe`, `log_tc`, `load_capabilities`) unit-tested (`5/5` in `unit_tests/test_mobile_helpers.py`). |

## 5. Process & Governance
| ID | Feature | Location | Status | Notes |
|---|---|---|---|---|
| `PROC-01` | Agent Pre-Flight Checklist | `AGENTS.md` | Done | Enforces branch-first, tracker read/write, and Stage 0 Draft Review Gate (`b909554`). |
| `PROC-02` | Engineering Trackers | `docs/tracker/HANDOFF.md`, `LESSONS.md`, `FEATURES.md`, `PROGRESS.md` | Done | Handoff baseline, lessons learned, feature inventory, and progress log. |
