---
name: mahyra-qa-conventions
description: Naming, module grouping, DB registration, and evidence logging conventions for Mahyra QA test cases in mahyrai-core.
---

# Mahyra QA Conventions

Follow these rules whenever creating, updating, or registering QA tests in `mahyrai-core`:

## 1. Module Naming & Grouping (1 App/URL = 1 Module)
- Use a **human-readable Title Case name** with a platform prefix: `<Platform> <App Name>`
  - Web apps: `Web Donor RSCM`, `Web SauceDemo`, `Web Dummy API`
  - Mobile apps: `Mobile <App Name>`
  - API services: `API <Service Name>`
- **Never** use snake_case slugs like `donor_rscm_web` as the module name.
- **1 App / Base URL = 1 Module:** Group all journeys for the same application under the exact same `module` string in `test_cases` (e.g., `Web Donor RSCM`), and differentiate journeys by `pytest_path` (`tests/test_donor_rscm_admin_login.py`, `tests/test_donor_rscm_registration.py`, etc.).

## 2. Workspace Isolation
- Always register `test_cases`, `test_steps`, `test_data`, and `test_vars` using `db.resolve_workspace()` — never hardcode `'default'`.

## 3. Runner Evidence & Log Format
- Capture Playwright screenshots with `tests/evidence.py` (`snap`, `snap_val`) and video with `save_playwright_video()` from `tests/web_helpers.py`.
- Emit one summary line per test case using hyphenated codes so `runner.html` renders the Expected/Result box:
  `[TC] TC-DONOR-01 | Expected: ... | Result: ...`
