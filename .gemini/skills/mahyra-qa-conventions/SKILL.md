---
name: mahyra-qa-conventions
description: Naming, module grouping, DB registration, and evidence logging conventions for Mahyra QA test cases in mahyrai-core.
---

# Mahyra QA Conventions

Follow these rules whenever creating, updating, or registering QA tests in `mahyrai-core` (**mandatory across all subscription tiers: `free`, `bronze`, `pro`, `enterprise`**):

## 0. Mandatory Test Creation & Auto-Registration Workflow (All Tiers)
1. **Draft TC First (Always Show Draft + Save It):**
   - When the user asks to create a test case, **always present the Draft first in chat**: the plan (app/URL, whether you will explore it), `module`, TC code(s), title, and **numbered test steps with expected results** for the tester to review.
   - Also save it so it appears in the dashboard as a draft — **never hand-write SQL**:
     `db.register_test_case(code, title, module, steps=[{"action":..,"test_data":..,"expected":..}], vars={...}, pytest_path="tests/<workspace_id>/test_<app>_<journey>.py", status="draft")`
   - Highlight sensitive/irreversible flows (**payments, real OTP/SMS/email blasts, destructive deletes, production mutation**) and wait for explicit approval.
2. **Approve, Write, Run:**
   - After the user approves: `db.approve_test_case(code)`, then write the script (non-`default` workspaces: `tests/<workspace_id>/...`; never silently run pre-existing `tests/*.py` from `default`) and run `sh run_tc.sh <caps> <file>`.
   - `run_tc.sh` runs `workspace_guard.py`: non-`default` workspaces can only run files registered to an **approved** (non-draft) TC of their own workspace; otherwise it exits `3` with instructions.
   - Reuse the existing Application (`module`) / Journey (`pytest_path`) if present (check via `db.get_connection()` on `test_cases`); otherwise create them with the helper above.
   - Query `db.get_connection()` (`test_cases` table) under `db.resolve_workspace()` to check:
     - **Application (`module`):** Does this app/URL already exist? If yes, reuse its exact `module` name; if no, create it as `<Platform> <App Name>` (e.g., `Web Donor RSCM`).
     - **Journey (`pytest_path`):** Does this journey file already exist under that Application? If yes, add/append the new TC(s) into that existing journey file and DB; if no, create a new `tests/test_<app_slug>_<journey_slug>.py` file and register it.

## 1. Module Naming & Grouping (1 App/URL = 1 Module)
- Use a **human-readable Title Case name** with a platform prefix: `<Platform> <App Name>`
  - Web apps: `Web Donor RSCM`, `Web SauceDemo`, `Web Dummy API`
  - Mobile apps: `Mobile <App Name>`
  - API services: `API <Service Name>`
- **Never** use snake_case slugs like `donor_rscm_web` as the module name.
- **1 App / Base URL = 1 Module:** Group all journeys for the same application under the exact same `module` string in `test_cases` (e.g., `Web Donor RSCM`), and differentiate journeys by `pytest_path` (`tests/test_donor_rscm_admin_login.py`, `tests/test_donor_rscm_registration.py`, etc.).

## 2. Workspace Isolation & Editable Test Data
- Always register `test_cases`, `test_steps`, `test_data`, and `test_vars` using `db.resolve_workspace()` — never hardcode `'default'`.
- Never mention or leak test cases, runs, or files belonging to another workspace; treat each workspace as an independent environment.
- For non-`default` workspaces, place newly generated test files under `tests/<workspace_id>/test_<app_slug>_<journey_slug>.py` so different users/workspaces never overwrite each other's scripts.
- **Distinguish editable vs non-editable test data:**
  - **Editable inputs (`test_vars`):** Store user-editable parameters (e.g., `url`, `email`, `password`, `wrong_password`, `keyword`) in `test_vars` **without** a leading `_`. The dashboard renders these as editable input fields and injects them at runtime as `TC_VARS` / `TC_<KEY>` (read via `tests/tcdata.py` or `os.getenv("TC_<KEY>")`).
  - **Non-editable metadata:** Store `pytest_path` / `ios_pytest_path` in `test_data`, and reserved summary fields (e.g., `_precondition`) in `test_vars` **with** a leading `_`.
- Always read editable test data in pytest scripts via `tests/tcdata.py` (or `os.getenv("TC_<KEY>")`) with sensible defaults so edits in the Dashboard UI take effect immediately.

## 3. Runner Evidence & Log Format
- Capture Playwright screenshots with `tests/evidence.py` (`snap`, `snap_val`) and video with `save_playwright_video()` from `tests/web_helpers.py`.
- Emit one summary line per test case using hyphenated codes so `runner.html` renders the Expected/Result box:
  `[TC] TC-DONOR-01 | Expected: ... | Result: ...`
