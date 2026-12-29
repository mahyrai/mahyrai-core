"""QA-only prompt context, strict workspace summary, and run diagnostics."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

import db
import secrets_crypto

QA_HARNESS_CONTEXT = (
    "[Mahyra QA Harness:\n"
    "- Role: Mahyra, QA engineer. ALWAYS match the user's language (ID->Bahasa Indonesia, EN->English). "
    "STRICT QA ONLY (Web/API/DB/Mobile): refuse building apps, starting local servers, or git ops; ask for target URL/API or public demo site.\n"
    "- UI: never reveal internal model codenames or CLI slash commands. Use `SCENARIO` (Approve/Revise/Reject/Run), Report/MP4, `↻ Compact/Handoff`, `test_vars`.\n"
    "- Runtime: `.venv/bin/python`, `.venv/bin/pytest`, `sh run_tc.sh <caps> <file>`. No `pip install`.\n"
    "- Helpers: `tests/{web,api,mobile}_helpers.py`, `evidence.py`, `tcdata.py` (`open_web_page` MP4). Vars: `test_vars` (no `_`). Log `[TC] <CODE> | Expected: ... | Result: ...`.\n"
    "- Isolation: active `WORKSPACE_ID` ONLY.\n"
    "- 4-PHASE: 1) Explore/Plan (read-only). "
    "2) Draft: TC (code, module, title, priority, tags, steps, expected, test_vars) + `qa_harness.tc_cli draft --json '<...>'` (or `reject <CODE>`). STOP for approval. "
    "3) `qa_harness.tc_cli approve <CODE>`, write `tests/<workspace_id>/`. "
    "4) `sh run_tc.sh`, verify PASSED & evidence.]"
)


def _load_meta(folder: Path) -> Optional[dict]:
    """Read meta.json inside a run directory if valid."""
    mf = folder / "meta.json"
    if not mf.exists():
        return None
    try:
        return json.loads(mf.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _pick_run_dir(runs_dir: Path, run_id: Optional[str]) -> Optional[Path]:
    """Select a run folder by run_id, or latest / latest_failed."""
    if not runs_dir.exists():
        return None
    if run_id and run_id not in ("latest", "latest_failed"):
        cand = runs_dir / Path(run_id).name
        return cand if cand.is_dir() else None
    dirs = sorted((d for d in runs_dir.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    if run_id == "latest_failed":
        for d in dirs:
            m = _load_meta(d)
            if m and m.get("status") in ("failed", "error"):
                return d
    return dirs[0] if dirs else None


def _decode_pytest_path(raw_val: Optional[str]) -> str:
    if not raw_val:
        return ""
    try:
        parsed = json.loads(raw_val)
        return str(parsed) if parsed is not None else ""
    except (json.JSONDecodeError, TypeError):
        return str(raw_val)


def build_workspace_context(workspace_id: str, max_journeys: int = 15, max_notes: int = 5) -> str:
    """Build a compact summary of apps/journeys & open QA notes belonging ONLY to workspace_id."""
    ws = (workspace_id or "default").strip() or "default"
    safe_ws = re.sub(r"[^A-Za-z0-9_.-]+", "_", ws).strip("._") or "workspace"
    script_dir = "tests/" if ws == "default" else f"tests/{safe_ws}/"
    lines = [
        "[Active Workspace Context:",
        f"- workspace_id: {ws}",
        f"- script_dir: {script_dir}",
    ]
    rows: list[tuple] = []
    try:
        conn = db.get_connection()
        try:
            rows = conn.execute(
                "SELECT tc.module, tc.status, td.value "
                "FROM test_cases tc "
                "LEFT JOIN test_data td "
                "  ON td.tc_id = tc.id AND td.key = 'pytest_path' AND td.workspace_id = tc.workspace_id "
                "WHERE tc.workspace_id = ?",
                (ws,),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        lines.append("- existing apps/journeys: (unavailable)]")
        return "\n".join(lines)

    def _append_open_notes(target_lines: list[str]) -> None:
        notes: list[dict] = []
        try:
            notes = db.list_qa_notes(status="open", limit=max_notes, workspace_id=ws)
        except Exception:
            notes = []
        if not notes:
            return
        if target_lines and target_lines[-1].endswith("]"):
            target_lines[-1] = target_lines[-1][:-1]
        target_lines.append("- workspace QA notes (open):")
        for n in notes:
            scope_parts = [p for p in (n.get("module"), n.get("tc_code")) if p]
            scope = f"{' / '.join(scope_parts)}: " if scope_parts else ""
            summary = " ".join(str(n.get("summary") or "").split())[:140]
            target_lines.append(f"  * [{n.get('category', 'note')}] {scope}{summary}")
        target_lines[-1] = target_lines[-1] + "]"

    if not rows:
        lines.append(
            f"- existing apps/journeys: (none yet — create new Application '<Platform> <App Name>' "
            f"& {script_dir}test_<app>_<journey>.py)]"
        )
        _append_open_notes(lines)
        return "\n".join(lines)

    grouped: dict[tuple[str, str], list[int]] = {}
    for module, status, raw_path in rows:
        mod = module or "(unnamed)"
        ppath = _decode_pytest_path(raw_path)
        counts = grouped.setdefault((mod, ppath), [0, 0])
        if status == "active":
            counts[0] += 1
        else:
            counts[1] += 1

    lines.append("- existing apps/journeys:")
    for (module, ppath), (active_cnt, draft_cnt) in sorted(grouped.items())[:max_journeys]:
        target = ppath or "(no script yet)"
        lines.append(f"  * {module} -> {target} ({active_cnt} active, {draft_cnt} draft)")
    lines.append("- Reuse existing module & pytest_path when adding TCs to the same app/journey.]")
    _append_open_notes(lines)
    return "\n".join(lines)


def build_run_context(runs_dir: Path, run_id: Optional[str] = None) -> str:
    """Build a compact QA run summary (without developer repo references) for AI troubleshooting."""
    rdir = _pick_run_dir(runs_dir, run_id)
    if not rdir:
        return ""
    meta = _load_meta(rdir) or {}
    lines = [
        f"[Konteks Run Test Harness: {rdir.name}]",
        f"- status: {meta.get('status', 'unknown')} | caps: {meta.get('caps', '-')} | "
        f"duration: {meta.get('duration', '-')}s | source: {meta.get('source', 'dashboard')}",
    ]
    if meta.get("tests"):
        lines.append(f"- tests: {', '.join(meta['tests'])}")

    failures: list[str] = []
    rxml = rdir / "result.xml"
    if rxml.exists():
        try:
            root = ET.fromstring(rxml.read_text(errors="replace"))
            for tc in root.iter("testcase"):
                for tag in ("failure", "error"):
                    el = tc.find(tag)
                    if el is not None:
                        msg = (el.attrib.get("message") or "").strip().splitlines()[0:1]
                        msg_s = msg[0][:180] if msg else ""
                        body = "\n".join((el.text or "").strip().splitlines()[-6:])
                        failures.append(
                            f"  * {tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')} [{tag}] {msg_s}\n"
                            + (f"    {body[:400]}" if body else "")
                        )
            if failures:
                lines.append("- kegagalan (result.xml):")
                lines.extend(failures[:5])
        except ET.ParseError:
            pass

    if not failures:
        olog = rdir / "output.log"
        if olog.is_file():
            try:
                raw_lines = [ln for ln in olog.read_text(errors="replace").splitlines() if ln.strip()]
                tail_lines = raw_lines[-35:]
                signals = (
                    "E ", "FAILED", "Error", "Timeout", "Assertion",
                    "intercepts pointer events", "Traceback", "Locator.",
                )
                hit_lines = [ln for ln in tail_lines if any(sig in ln for sig in signals)]
                picked = hit_lines[-25:] if hit_lines else tail_lines[-20:]
                snippet = "\n".join(f"    {ln}" for ln in picked)[:1200]
                if snippet:
                    lines.append("- log kegagalan (output.log):")
                    lines.append(snippet)
            except OSError:
                pass

    ev_dir = rdir / "evidence"
    if ev_dir.is_dir():
        files = sorted(f.name for f in ev_dir.iterdir() if f.is_file())
        if files:
            rel_ev = f"runs/{rdir.name}/evidence"
            lines.append(f"- evidence ({rel_ev}): {', '.join(files[:10])}")
            xmls = [f"{rel_ev}/{f}" for f in files if f.endswith(".xml")]
            if xmls:
                lines.append(f"- UI hierarchy XML fail: {', '.join(xmls[:3])}")

    lines.extend([
        "- panduan troubleshoot:",
        "  1) inspeksi file test milik workspace & pesan error di result.xml / output.log",
        "  2) periksa evidence (.png / UI hierarchy .xml) bila tersedia",
        "  3) saat diminta troubleshoot/analisis, jelaskan akar masalah + rencana perbaikan konkret; "
        "saat user meminta 'fix'/'perbaiki', langsung baca file, perbaiki via edit_file, dan verifikasi via run_test",
    ])
    return secrets_crypto.sanitize_paths("\n".join(lines))
