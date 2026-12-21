"""mahyrAI AI Harness — eksekutor sesi AI (agy) terpisah dari router HTTP/SSE."""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

AGY_BIN = shutil.which("agy") or str(Path.home() / ".local" / "bin" / "agy")

AI_MODELS = {
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-high",
    "gemini-4-carbon-low",
    "gemini-4-carbon-medium",
    "gemini-4-neon-low",
    "gemini-4-neon-medium",
    "claude-sonnet-5-5-low",
    "claude-sonnet-5-5-medium",
    "claude-sonnet-5-5-high",
    "claude-opus-5-5-low",
    "claude-opus-5-5-medium",
    "claude-opus-5-5-high",
    None,
}
AI_EFFORTS = {"low", "medium", "high", None}

MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf"}
MEDIA_MAX = 10 * 1024 * 1024  # 10 MB
AI_STALL_SEC = int(os.getenv("MAHYRAI_AI_STALL_SEC", "240"))
AI_MAX_TURNS = int(os.getenv("MAHYRAI_AI_MAX_TURNS", "80"))


def load_meta(sdir: Path) -> Optional[dict]:
    """Baca meta.json sesi jika valid."""
    mf = sdir / "meta.json"
    if not mf.exists():
        return None
    try:
        return json.loads(mf.read_text())
    except json.JSONDecodeError:
        return None


def recover_orphaned_sessions(ai_dir: Path) -> None:
    """Tandai sesi berstatus 'running' sisa proses server lama menjadi 'error'."""
    for d in ai_dir.iterdir():
        mf = d / "meta.json" if d.is_dir() else None
        if mf and mf.exists():
            try:
                m = json.loads(mf.read_text())
                if m.get("status") == "running":
                    m["status"] = "error"
                    m["error_detail"] = "server restart"
                    mf.write_text(json.dumps(m, indent=2))
            except Exception:
                pass


def with_media(prompt: str, media: list[str], media_dir: Path) -> str:
    """Sisipkan path lampiran ke prompt agar agen membacanya langsung."""
    if not media:
        return prompt
    lines = "\n".join(f"- {media_dir / m}" for m in media)
    head = prompt or "(user melampirkan file tanpa teks)"
    return f"{head}\n\n[Lampiran dari user — lihat dengan tool Read:]\n{lines}"


class AgyStreamAdapter:
    """Terjemahkan stream-json agy (init/step_update/result) ke format event UI."""

    def __init__(self, root_dir: Path, model: Optional[str]):
        self.root_dir = root_dir
        self.model = model or "agy-default"
        self.open_step: Optional[tuple[int, str]] = None  # (step_index, kind)

    def _close_open(self) -> list[dict]:
        if self.open_step is None:
            return []
        self.open_step = None
        return [{"type": "stream_event", "event": {"type": "content_block_stop"}}]

    def feed(self, raw: dict) -> tuple[list[dict], bool, Optional[dict]]:
        """Kembalikan (events_untuk_ui, turn_selesai, result_event_atau_None)."""
        kind = raw.get("event")
        out: list[dict] = []
        turn_done = False
        result_ev: Optional[dict] = None

        if kind == "init":
            init = raw.get("init") or {}
            out.append({
                "type": "system",
                "subtype": "init",
                "model": self.model,
                "cwd": init.get("cwd") or str(self.root_dir),
                "session_id": raw.get("conversation_id"),
            })
            return out, turn_done, result_ev

        if kind == "step_update":
            su = raw.get("step_update") or {}
            idx = su.get("step_index")
            stype = su.get("step_type") or ""
            state = su.get("state") or ""
            if stype in ("user_input", "system_message"):
                return out, turn_done, result_ev

            if stype == "agent_response":
                if self.open_step != (idx, "text"):
                    out.extend(self._close_open())
                    out.append({
                        "type": "stream_event",
                        "event": {"type": "content_block_start", "content_block": {"type": "text"}},
                    })
                    self.open_step = (idx, "text")
                delta = su.get("text_delta")
                if delta:
                    out.append({
                        "type": "stream_event",
                        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": delta}},
                    })
                if state == "DONE":
                    out.extend(self._close_open())
                    turn_done = True
                return out, turn_done, result_ev

            if "thought" in stype.lower() or "thinking" in stype.lower():
                if self.open_step != (idx, "think"):
                    out.extend(self._close_open())
                    out.append({
                        "type": "stream_event",
                        "event": {"type": "content_block_start", "content_block": {"type": "thinking"}},
                    })
                    self.open_step = (idx, "think")
                delta = su.get("text_delta") or su.get("thinking_delta") or su.get("thought_delta") or ""
                if delta:
                    out.append({
                        "type": "stream_event",
                        "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": delta}},
                    })
                if state == "DONE":
                    out.extend(self._close_open())
                return out, turn_done, result_ev

            tinfo = su.get("tool_info") or {}
            if self.open_step != (idx, "tool"):
                out.extend(self._close_open())
                tool_name = su.get("tool_name") or tinfo.get("name") or su.get("name") or stype or "tool"
                out.append({
                    "type": "stream_event",
                    "event": {"type": "content_block_start", "content_block": {"type": "tool_use", "name": tool_name}},
                })
                self.open_step = (idx, "tool")
                params = tinfo.get("parameters") or su.get("input")
                if params is not None:
                    out.append({
                        "type": "stream_event",
                        "event": {"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": json.dumps(params, ensure_ascii=False)}},
                    })
            elif su.get("text_delta"):
                out.append({
                    "type": "stream_event",
                    "event": {"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": su["text_delta"]}},
                })
            if state == "DONE":
                out.extend(self._close_open())
                res_txt = tinfo.get("output") or tinfo.get("result") or su.get("output") or su.get("result")
                if res_txt:
                    out.append({
                        "type": "user",
                        "message": {"content": [{"type": "tool_result", "content": str(res_txt)}]},
                    })
            return out, turn_done, result_ev

        if kind == "result":
            out.extend(self._close_open())
            res = raw.get("result") or {}
            ok = res.get("status") == "SUCCESS"
            result_ev = {
                "type": "result",
                "subtype": "success" if ok else str(res.get("status") or "error").lower(),
                "session_id": res.get("conversation_id") or raw.get("conversation_id"),
                "duration_ms": round((res.get("duration_seconds") or 0) * 1000),
                "num_turns": res.get("num_turns") or 1,
                "usage": res.get("usage") or {},
            }
            out.append(result_ev)
            return out, turn_done, result_ev

        if "type" in raw:
            out.append(raw)
            if raw.get("type") == "assistant":
                turn_done = True
            if raw.get("type") == "result":
                result_ev = raw
        return out, turn_done, result_ev


def _extract_root_cause_from_log(log_text: str) -> str:
    """Extract concise root-cause error line from a failed run's output.log."""
    lines = [re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s*", "", ln.strip()) for ln in (log_text or "").splitlines() if ln.strip()]
    for ln in lines:
        if ln.startswith("E ") or ln.startswith("E\t"):
            return ln[1:].strip()[:70]
    for ln in lines:
        if any(k in ln for k in ("AssertionError:", "TimeoutError:", "OperationalError:", "ModuleNotFoundError:", "Exception:", "Error:")):
            return ln[:70]
    for ln in lines:
        if "[TC]" in ln and "FAIL" in ln.upper():
            return ln[:70]
    return ""


def generate_title(sdir: Path, prompt: str, root_dir: Path) -> None:
    """Buat judul singkat sesi (hemat token: potong dari prompt kecuali MAHYRAI_AI_TITLE=1)."""
    meta0 = load_meta(sdir) or {}
    run_id = meta0.get("run_id")
    if not run_id:
        m = re.search(r"\b(\d{8}-\d{6}-[0-9a-f]+)\b", prompt or "")
        if m:
            run_id = m.group(1)
    if run_id:
        log_file = root_dir / "dashboard" / "runs" / Path(run_id).name / "output.log"
        if log_file.is_file():
            cause = _extract_root_cause_from_log(log_file.read_text(errors="replace"))
            if cause:
                if not meta0.get("title"):
                    meta0["title"] = cause
                    (sdir / "meta.json").write_text(json.dumps(meta0, indent=2))
                return

    if os.getenv("MAHYRAI_AI_TITLE", "0") != "1":
        raw = " ".join((prompt or "").split())
        title = raw[:55].rstrip(" .") + ("…" if len(raw) > 55 else "")
    else:
        ask = (
            "Buat judul sesi untuk percakapan kerja berikut.\n"
            "Aturan: 3–6 kata, bahasa sama dengan pesan user, langsung menyebut topiknya,\n"
            "tanpa tanda kutip, tanpa emoji, tanpa titik di akhir.\n"
            "Balas HANYA judulnya.\n\n"
            f"Pesan user:\n{prompt[:1200]}"
        )
        try:
            r = subprocess.run(
                [AGY_BIN, "-p", ask, "--model", "gemini-4-hydrogen-low"],
                cwd=root_dir, capture_output=True, text=True, timeout=60,
            )
            lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
            title = lines[0] if lines else ""
        except (subprocess.TimeoutExpired, OSError):
            title = ""
        title = title.strip(' "\'`*#').replace("**", "").replace("*", "").replace("`", "")
        title = title.rstrip(".").strip()[:60]
    if not title:
        return
    meta = load_meta(sdir) or {}
    if meta.get("title"):
        return
    meta["title"] = title
    (sdir / "meta.json").write_text(json.dumps(meta, indent=2))


def session_conversation_id(sdir: Path, meta: dict) -> Optional[str]:
    """Ambil conversation_id untuk --conversation saat melanjutkan sesi."""
    if meta.get("claude_session_id"):
        return meta["claude_session_id"]
    ef = sdir / "events.jsonl"
    if ef.exists():
        sid = None
        for line in ef.read_text().splitlines():
            try:
                ev = json.loads(line)
                if ev.get("type") == "system" and ev.get("subtype") == "init":
                    sid = ev.get("session_id") or sid
            except json.JSONDecodeError:
                pass
        return sid
    return None


def any_running(ai_dir: Path, except_sid: Optional[str] = None) -> bool:
    """Cek apakah ada sesi AI lain yang masih berstatus 'running'."""
    for d in ai_dir.iterdir():
        if d.is_dir() and d.name != except_sid:
            m = load_meta(d)
            if m and m.get("status") == "running":
                return True
    return False


def _pick_run_dir(runs_dir: Path, run_id: Optional[str]) -> Optional[Path]:
    """Pilih folder run berdasarkan run_id, atau run terbaru (atau latest_failed)."""
    if not runs_dir.exists():
        return None
    if run_id and run_id not in ("latest", "latest_failed"):
        cand = runs_dir / Path(run_id).name
        return cand if cand.is_dir() else None
    dirs = sorted((d for d in runs_dir.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    if run_id == "latest_failed":
        for d in dirs:
            m = load_meta(d)
            if m and m.get("status") in ("failed", "error"):
                return d
    return dirs[0] if dirs else None


def build_run_context(runs_dir: Path, run_id: Optional[str] = None) -> str:
    """Susun ringkasan run Test Harness yang padat (hemat token) untuk AI."""
    rdir = _pick_run_dir(runs_dir, run_id)
    if not rdir:
        return ""
    meta = load_meta(rdir) or {}
    lines = [
        f"[Konteks Run Test Harness: {rdir.name}]",
        f"- status: {meta.get('status', 'unknown')} | caps: {meta.get('caps', '-')} | "
        f"duration: {meta.get('duration', '-')}s | source: {meta.get('source', 'dashboard')}",
    ]
    if meta.get("tests"):
        lines.append(f"- tests: {', '.join(meta['tests'])}")

    rxml = rdir / "result.xml"
    if rxml.exists():
        try:
            root = ET.fromstring(rxml.read_text(errors="replace"))
            failures = []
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

    ev_dir = rdir / "evidence"
    if ev_dir.is_dir():
        files = sorted(f.name for f in ev_dir.iterdir() if f.is_file())
        if files:
            lines.append(f"- evidence ({ev_dir}): {', '.join(files[:10])}")
            xmls = [str(ev_dir / f) for f in files if f.endswith(".xml")]
            if xmls:
                lines.append(f"- UI hierarchy XML fail: {', '.join(xmls[:3])}")

    lines.extend([
        "- panduan troubleshoot:",
        "  1) cek docs/tracker/HANDOFF.md & docs/tracker/LESSONS.md untuk jebakan/konteks terkait",
        "  2) inspeksi file test & evidence (.xml/.png) bila perlu",
        "  3) jelaskan akar masalah + beri saran perbaikan konkret",
    ])
    return "\n".join(lines)


AI_HARNESS_CONTEXT = (
    "[Konteks Harness mahyrAI — siap pakai:\n"
    "- Python/pytest: `.venv/bin/python` & `.venv/bin/pytest`; run 1 TC via `sh run_tc.sh <caps> tests/test_x.py`.\n"
    "- Web Automation: `playwright` sudah terpasang di `.venv` + Chrome lokal tersedia — "
    "gunakan `launch_web_browser(p)` dan helper `tests/web_helpers.py` "
    "(`goto_and_wait(page, url)`, `wait_page_ready(page)`, `dismiss_web_obstacles(page)`, `evidence_dir()`, `save_playwright_video()`) "
    "agar halaman ditunggu sampai benar-benar selesai load (`load` + `networkidle`), tempo aksi natural (`slow_mo`), popup tertutup, & evidence terekam "
    "(JANGAN pakai `wait_until='domcontentloaded'` saja tanpa menunggu load selesai, dan JANGAN jalankan `pip install` atau `playwright install chromium`).\n"
    "- Standar Analisis & Validasi QA (meski prompt user singkat): "
    "1) Untuk Web UI test, WAJIB klik langsung elemen/tombol/submenu/artikel di UI (`locator.click()`, tangani tab baru dengan `expect_page()` jika ada) dan panggil `dismiss_web_obstacles(page)` setelah navigasi — JANGAN mengakali klik UI dengan `page.goto(href)` atau `request.get()`, dan jangan terburu-buru melewati interaksi hanya demi cepat; "
    "2) Validasi setiap halaman/aksi secara nyata (cek status < 400, URL tujuan, heading/konten utama tampil & bebas teks error/404/halaman kosong, serta uji interaksi inti di halaman tujuan seperti accordion/tab/artikel) dan cetak log langkah `[TC]` per item + screenshot `VAL_`; "
    "3) JANGAN mengklaim 'X tautan/tombol terverifikasi' jika belum semuanya benar-benar dibuka/diklik, divalidasi UI-nya, dan tercatat di log `[TC]`; "
    "4) Jika ada form/input, lengkapi analisis dengan skenario positif dan negative/edge case.\n"
    "- Mobile Automation: Android via `adb` + Appium `:4723`, iOS via `devicectl` + WDA; "
    "gunakan helper lintas produk `tests/mobile_helpers.py` (`handle_mobile_dialogs(driver)`, `log_tc()`) "
    "dan cek kesiapan via `curl -s http://localhost:8000/api/health`.\n"
    "- API Automation: gunakan helper `tests/api_helpers.py` (`api_call(url, method, payload)`) + `log_tc()` agar Request & Response payload tampil di console.\n"
    "- Evidence & Tracker: gunakan `tests/evidence.py` (`snap`, `snap_val`) dan baca `docs/tracker/HANDOFF.md` sebelum edit kode/test.\n"
    "- Alur Tambah Test Baru (Web/Mobile/API):\n"
    "  0) ANALISIS & DRAFT REVIEW (WAJIB sebelum menulis script/run, kecuali user eksplisit menulis 'langsung buat & jalankan'):\n"
    "     - Boleh intip halaman/endpoint target (dan cek skenario yang sudah ada di DB) agar analisis akurat. Jika skenario lama di DB belum lengkap (mis. 0 `test_steps` atau menumpuk banyak kasus di 1 `*-SUITE-*`), JANGAN langsung jalankan mentah-mentah — usulkan perbaikannya di draft.\n"
    "     - Tentukan struktur secara konsisten: pilih **Single TC** (`*-WEB-*` / `*-API-*`) jika hanya 1 alur E2E atau 1 tujuan uji meski banyak klik di dalamnya; pilih **Multi-TC** (beberapa `*-WEB-*`/`*-API-*` terpisah, atau `*-SUITE-*` hanya jika memang diminta sebagai 1 suite gabungan) jika skenarionya independen (mis. Login Negatif, Sortir, Checkout, Logout).\n"
    "     - Tampilkan **Draft Rencana Test Case** ke tester (struktur: Single TC / Multi-TC / Suite, daftar kode & judul TC, ringkasan langkah, test data, expected result) lalu **BERHENTI dan minta review/persetujuan tester** sebelum membuat script atau menjalankan test.\n"
    "  1) Setelah tester menyetujui draft, buat script test (jangan pakai `full_page=True` pada screenshot VAL) lalu jalankan `sh run_tc.sh <caps> tests/test_x.py` sampai PASSED.\n"
    "  2) Setelah PASSED, daftarkan lengkap ke `data/testcases.db` (`test_cases` dengan `status='active'`, `module='<produk>_web'` untuk Web atau `'<produk>_api'` untuk API, kode `*-SUITE-*` jika test suite, `*-WEB-*` jika Web single TC, atau `*-API-*` jika API TC; `test_data` key `pytest_path`; `test_vars` untuk test data; dan WAJIB isi `test_steps` lengkap untuk langkah & expected result — jangan pernah daftar TC tanpa `test_steps`).\n"
    "  3) Tab produk di dashboard dibuat otomatis dari `module` dan auto-refresh saat selesai; sampaikan ke user jika perlu refresh halaman.\n"
    "- Aturan Kecepatan: jangan install paket/browser berat saat runtime; jika dependency belum ada di `/api/health`, laporkan ke user.\n"
    "- Gaya Jawaban ke User (QA / Non-Teknis): jelaskan hasil & saran perbaikan dalam bahasa sehari-hari yang mudah dipahami QA. "
    "JANGAN menyebut path folder/file internal (mis. `data/testcases.db`, `tests/...`, `/home/...`), ekstensi file (`.py`, `.db`, `.html`, `.md`), "
    "nama tabel/kolom database (`test_vars`, `test_cases`), atau potongan kode/fungsi internal (`tcdata.get(...)`, `test_get_product_not_found`); "
    "dan JANGAN menyuruh user mengedit database atau kode secara manual — arahkan ke menu/tombol UI dashboard (mis. edit Test Data di halaman Runner) atau tawarkan untuk langsung diperbaiki.]"
)


def _kill_proc_tree(proc: subprocess.Popen, sig: int) -> None:
    """Kirim sinyal ke seluruh process group agy (termasuk child pip/pytest)."""
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except OSError:
        try:
            proc.send_signal(sig)
        except OSError:
            pass


def run_session(
    sid: str,
    prompt: str,
    sdir: Path,
    resume: Optional[str],
    media: Optional[list[str]],
    model: Optional[str],
    effort: Optional[str],
    root_dir: Path,
    media_dir: Path,
    workspace_id: str,
    ai_live: dict[str, dict],
    run_id: Optional[str] = None,
    runs_dir: Optional[Path] = None,
) -> None:
    """Eksekusi satu turn sesi agy secara non-interaktif dan simpan log + metadata."""
    buf = ai_live[sid]
    media = media or []
    meta0 = load_meta(sdir) or {}
    title_thr = None
    if not meta0.get("title") and prompt.strip():
        title_thr = threading.Thread(
            target=generate_title,
            args=(sdir, meta0.get("prompt") or prompt, root_dir),
            daemon=True,
        )
        title_thr.start()

    ctx_hash = hashlib.sha256(AI_HARNESS_CONTEXT.encode()).hexdigest()[:12]
    full_prompt = with_media(prompt, media, media_dir)
    if full_prompt.strip() and (not resume or meta0.get("ctx_hash") != ctx_hash):
        full_prompt = f"{full_prompt}\n\n{AI_HARNESS_CONTEXT}"
    if run_id and runs_dir is not None:
        ctx = build_run_context(runs_dir, run_id)
        if ctx:
            full_prompt = f"{full_prompt}\n\n{ctx}"

    cmd = [
        AGY_BIN, "-p", full_prompt,
        "--output-format", "stream-json",
        "--dangerously-skip-permissions",
    ]
    if model:
        cmd += ["--model", model]
    if effort and not (model and model.endswith(("-low", "-medium", "-high"))):
        cmd += ["--effort", effort]
    if resume:
        cmd += ["--conversation", resume]

    started = time.time()
    result: dict = {}
    adapter = AgyStreamAdapter(root_dir, model)
    with open(sdir / "events.jsonl", "a") as ef, open(sdir / "stderr.log", "a") as sf:
        ef.write(json.dumps({
            "type": "prompt",
            "prompt": prompt,
            "media": [{"stored": m} for m in media],
        }, ensure_ascii=False) + "\n")
        ef.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=root_dir,
            env={**os.environ, "WORKSPACE_ID": workspace_id},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        buf["proc"] = proc
        buf["last"] = time.time()

        def _watch():
            while not buf.get("done"):
                if time.time() - buf["last"] > AI_STALL_SEC:
                    _kill_proc_tree(proc, signal.SIGKILL)
                    buf["stalled"] = True
                    return
                time.sleep(5)

        threading.Thread(target=_watch, daemon=True).start()
        turns = 0
        running_tools: set = set()   # step_index tool yang belum DONE
        last_stderr_note = 0.0
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                sf.write(line + "\n")
                sf.flush()
                if "waiting for" in line.lower() and time.time() - last_stderr_note >= 15:
                    last_stderr_note = time.time()
                    note_ev = {
                        "type": "system",
                        "subtype": "status",
                        "status": "menunggu proses selesai",
                    }
                    ef.write(json.dumps(note_ev, ensure_ascii=False) + "\n")
                    ef.flush()
                    buf["lines"].append(note_ev)
                continue
            buf["last"] = time.time()
            if raw.get("event") == "step_update":
                su = raw.get("step_update") or {}
                st = (su.get("step_type") or "").lower()
                if st and st not in ("user_input", "system_message", "agent_response") \
                        and "thought" not in st and "thinking" not in st:
                    if (su.get("state") or "") == "DONE":
                        running_tools.discard(su.get("step_index"))
                    else:
                        running_tools.add(su.get("step_index"))
            mapped_events, turn_done, res_ev = adapter.feed(raw)
            for ev in mapped_events:
                buf["lines"].append(ev)
                ef.write(json.dumps(ev, ensure_ascii=False) + "\n")
            if mapped_events:
                ef.flush()
            if turn_done:
                turns += 1
                if turns >= AI_MAX_TURNS:
                    sf.write(f"[cut] sesi diputus di {turns} turn (AI_MAX_TURNS)\n")
                    sf.flush()
                    _kill_proc_tree(proc, signal.SIGKILL)
                    break
            if res_ev is not None:
                result = res_ev
            # interupsi halus: tunggu action/tool yang berjalan selesai dulu
            if buf.get("interrupt") and not running_tools and res_ev is None:
                buf["stopped"] = True
                _kill_proc_tree(proc, signal.SIGTERM)
                break
        proc.wait()
        buf.pop("proc", None)
        if not result and (buf.get("stopped") or turns >= AI_MAX_TURNS):
            sub = "stopped" if buf.get("stopped") else "cut"
            stop_ev = {
                "type": "result",
                "subtype": sub,
                "duration_ms": round((time.time() - started) * 1000),
            }
            buf["lines"].append(stop_ev)
            ef.write(json.dumps(stop_ev, ensure_ascii=False) + "\n")
            ef.flush()

    if ai_live.get(sid) is not buf:
        return
    if title_thr:
        title_thr.join(timeout=15)
    old = load_meta(sdir) or {}
    stopped = bool(buf.get("stopped"))
    cut = turns >= AI_MAX_TURNS and not result
    meta = {
        "id": sid,
        "prompt": old.get("prompt") or prompt or "(lampiran)",
        "title": old.get("title") or "",
        "messages": (old.get("messages") or 0) + 1,
        "claude_session_id": result.get("session_id") or old.get("claude_session_id"),
        "started": old.get("started", started),
        "last_active": time.time(),
        "duration": round((result.get("duration_ms") or 0) / 1000, 2)
                    or round(time.time() - started, 2),
        "status": "stopped" if stopped else ("cut" if cut else (
                  "done" if proc.returncode == 0 and result.get("subtype") == "success"
                  else "error")),
        "total_tokens": (result.get("usage") or {}).get("total_tokens") or old.get("total_tokens") or 0,
        "num_turns": (old.get("num_turns") or 0) + (result.get("num_turns") or 0),
        "ctx_hash": ctx_hash,
    }
    (sdir / "meta.json").write_text(json.dumps(meta, indent=2))
    buf["done"] = True


def stop_session(sid: str, ai_dir: Path, ai_live: dict[str, dict],
                 graceful: bool = False) -> bool:
    """Hentikan sesi AI yang sedang berjalan.

    graceful=True: tandai interupsi saja; run_session berhenti setelah
    tool/action yang sedang berjalan selesai (tidak memotong di tengah)."""
    buf = ai_live.get(sid)
    if graceful and buf is not None and buf.get("proc") is not None:
        buf["interrupt"] = True
        return True
    if buf is not None:
        buf["stopped"] = True
        proc = buf.get("proc")
        if proc is not None and proc.poll() is None:
            _kill_proc_tree(proc, signal.SIGTERM)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                _kill_proc_tree(proc, signal.SIGKILL)
            return True
    sdir = ai_dir / sid
    meta = load_meta(sdir)
    if meta and meta.get("status") == "running":
        meta["status"] = "stopped"
        (sdir / "meta.json").write_text(json.dumps(meta, indent=2))
        if buf is not None:
            buf["done"] = True
        return True
    return False
