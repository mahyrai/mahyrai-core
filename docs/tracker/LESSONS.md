# mahyrAI Core — Lessons Learned

*Last updated: 2026-12-22 01:12 WIB*

1. **`[PROCESS]` Always branch before editing:** Create a dedicated `feat/...`, `fix/...`, or `docs/...` branch from `master` before making changes.
2. **`[PROCESS]` Stage 0 Draft Review is mandatory:** Present the draft test plan (Single TC / Multi-TC / Suite, codes, steps, test data, expected result) and wait for explicit tester approval before writing test scripts or running them.
3. **`[PROCESS]` Track every change with prefixes:** Log minor and major fixes, UI tweaks, and pitfalls in `docs/tracker/HANDOFF.md` and `docs/tracker/LESSONS.md` using `[SETUP]`, `[UI]`, `[AI]`, `[TEST]`, `[FIX]`, `[HYGIENE]`, `[PROCESS]`.
4. **`[UI]` Module/code pattern matching:** `dummy_db_web` ends in `_web`, so DB/SQL row detection (`isDbRow`) must run *before* `isWebRow` to avoid showing browser icons on SQL tests.
5. **`[UI]` Cross-OS icon rendering:** Prefer inline SVGs over pictographic Unicode emojis so icons never render as tofu boxes (`▯`) on Linux terminals or minimal font setups.
6. **`[AI]` Clean root-cause titles:** Strip `[HH:MM:SS]` timestamp prefixes and `E ` pytest prefixes when extracting failure root causes for AI session titles.
7. **`[AI]` Keep harness context slim & use session handoff:** Avoid bloated `--conversation` chains and huge system prompts; point to `AGENTS.md`/helpers on-demand and use `↻ Handoff` (`build_session_handoff`) to carry state into a fresh session with 0 LLM tokens.
8. **`[FIX]` `systemd --user` PATH & `AGY_BIN` fallback:** `systemd` services do not load `.bashrc` PATH (`~/.gemini/bin`); always include `~/.gemini/bin/agy` in `AGY_BIN` fallback and catch `OSError` around `subprocess.Popen` so sessions never hang in `running`.
9. **`[TEST]` Runner Expected/Result box log format:** `runner.html` parses `[TC] <CODE> | Expected: <text> | Result: <text>` (with hyphens in `<CODE>`, e.g. `TC-DONOR-01`) to render the structured Expected/Result box in Console & History.
