# Mahyra QA Naming Conventions

This document defines the standard naming conventions for modules, journeys, test files, test case codes, and evidence logs in `mahyrai-core`.

## 1. Module Naming (`test_cases.module`)
- **Rule:** **1 App / Base URL = 1 Module**.
- **Format:** `<Platform> <App Name>` in human-readable Title Case (never snake_case slugs).
- **Platform Prefixes:**
  - `Web <App Name>` — e.g., `Web Donor RSCM`, `Web SauceDemo`, `Web Dummy API`
  - `Mobile <App Name>` — e.g., `Mobile KlikIndomaret`
  - `API <Service Name>` — e.g., `API Payment Gateway`
- All journeys belonging to the same application share the exact same `module` value in `data/testcases.db`, and are grouped under `db.resolve_workspace()`.
- **Mandatory Lookup (All Tiers):** Before creating a new Application or Journey, always inspect `data/testcases.db` under `db.resolve_workspace()`: reuse an existing Application (`module`) and Journey (`pytest_path`) if present, or create them if missing. Only pause for confirmation on sensitive flows (payments, real OTP/SMS/email, destructive/prod mutations).

## 2. Journey & Test File Naming (`pytest_path`)
- **File path format:** `tests/test_<app_slug>_<journey_slug>.py`
  - Example: `tests/test_donor_rscm_admin_login.py`
  - In the UI (`MODULES` tree), the app prefix (`donor_rscm_`) is stripped and the journey renders as `Admin Login`.
- **Function name format:** `test_<tc_code_lowercase>_<short_action>`
  - Example: `test_tc_donor_01_valid_login`
- **Single TC vs Suite:**
  - Single TC `pytest_path`: `tests/test_donor_rscm_admin_login.py::test_tc_donor_01_valid_login`
  - Suite `pytest_path`: `tests/test_donor_rscm_admin_login.py` (with `*-SUITE-*` code)

## 3. Test Case Codes
- **Database (`test_cases.code`):** Uppercase with underscores or hyphens, e.g., `TC_DONOR_01` or `TC-DONOR-01`.
- **Runner Evidence Logs (`output.log`):** Always use **hyphenated** codes with the `[TC]` prefix so `runner.html` renders the Expected / Result card:
  ```text
  [TC] TC-DONOR-01 | Expected: ... | Result: ...
  ```

## 4. Evidence Artifacts
- **Screenshots:** Use `snap()` and `snap_val()` from `tests/evidence.py`.
- **Video:** Call `save_playwright_video()` from `tests/web_helpers.py` so every run produces an `.mp4` recording in `runs/<run_id>/`.
