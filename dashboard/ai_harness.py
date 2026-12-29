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
from pathlib import Path
from typing import Optional

from dashboard import cms, openrouter_runner, subscription
from qa_harness.isolation import build_workspace_env, prepare_workspace_cwd
from qa_harness.prompts import (
    QA_HARNESS_CONTEXT,
    build_run_context,
    build_workspace_context,
)
from qa_harness.scope_guard import check_raw_event
import secrets_crypto

AI_HARNESS_CONTEXT = QA_HARNESS_CONTEXT

AGY_BIN = (
    os.getenv("AGY_BIN")
    or shutil.which("agy")
    or next((str(p) for p in (
        Path.home() / ".gemini" / "bin" / "agy",
        Path.home() / ".local" / "bin" / "agy",
    ) if p.is_file()), str(Path.home() / ".gemini" / "bin" / "agy"))
)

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
    "google/gemini-2.5-flash-lite",
    "google/gemini-3.1-flash-lite",
    "qwen/qwen3-coder-next",
    "google/gemini-2.5-pro-preview",
    "anthropic/claude-sonnet-4.6",
    "anthropic/claude-opus-4.6",
    None,
}
AI_EFFORTS = {"low", "medium", "high", None}

MEDIA_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".mp4", ".mov", ".webm", ".mkv",
    ".pdf", ".doc", ".docx", ".txt", ".md", ".csv",
    ".xlsx", ".xls", ".pptx", ".json", ".yaml", ".yml",
}
MEDIA_MAX = int(os.getenv("MAHYRAI_MEDIA_MAX_MB", "50")) * 1024 * 1024  # default 50 MB
AI_STALL_SEC = int(os.getenv("MAHYRAI_AI_STALL_SEC", "240"))
AI_MAX_TURNS = int(os.getenv("MAHYRAI_AI_MAX_TURNS", "80"))
AI_MAX_TOKENS_PER_TURN = int(os.getenv("MAHYRAI_MAX_TOKENS_PER_TURN", "250000"))
AI_AUTO_HANDOFF_TOKENS = int(os.getenv("MAHYRAI_AUTO_HANDOFF_TOKENS", "120000"))
AI_AUTO_HANDOFF_TURNS = int(os.getenv("MAHYRAI_AUTO_HANDOFF_TURNS", "12"))


def resolve_provider() -> str:
    """Resolve active LLM execution provider: 'openrouter' or 'agy'."""
    raw = os.getenv("MAHYRAI_AI_PROVIDER", "auto").strip().lower()
    if raw == "openrouter":
        return "openrouter"
    if raw == "agy":
        return "agy"
    return "openrouter" if os.getenv("OPENROUTER_API_KEY", "").strip() else "agy"


def _extract_usage_tokens(raw: dict) -> int:
    """Extract highest reported token usage count from any stream-json event."""
    best = 0
    for container in (
        raw.get("usage"),
        (raw.get("step_update") or {}).get("usage"),
        (raw.get("result") or {}).get("usage"),
    ):
        if not isinstance(container, dict):
            continue
        total = container.get("total_tokens")
        if total is None:
            total = (container.get("input_tokens") or 0) + (container.get("output_tokens") or 0)
        try:
            val = int(total or 0)
        except (TypeError, ValueError):
            val = 0
        if val > best:
            best = val
    return best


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
                    clean_res = secrets_crypto.sanitize_paths(str(res_txt))
                    out.append({
                        "type": "user",
                        "message": {"content": [{"type": "tool_result", "content": clean_res}]},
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


def generate_title(
    sdir: Path,
    prompt: str,
    root_dir: Path,
    runs_dir: Optional[Path] = None,
) -> None:
    """Buat judul singkat sesi (hemat token: potong dari prompt kecuali MAHYRAI_AI_TITLE=1)."""
    meta0 = load_meta(sdir) or {}
    run_id = meta0.get("run_id")
    if not run_id:
        m = re.search(r"\b(\d{8}-\d{6}-[0-9a-f]+)\b", prompt or "")
        if m:
            run_id = m.group(1)
    if run_id:
        base_runs = runs_dir if runs_dir is not None else (root_dir / "dashboard" / "runs")
        log_file = base_runs / Path(run_id).name / "output.log"
        if log_file.is_file():
            cause = _extract_root_cause_from_log(log_file.read_text(errors="replace"))
            if cause:
                if not meta0.get("title"):
                    meta0["title"] = cause
                    (sdir / "meta.json").write_text(json.dumps(meta0, indent=2))
                return

    if os.getenv("MAHYRAI_AI_TITLE", "0") != "1" or resolve_provider() == "openrouter":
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


def any_running(ai_dir: Path, except_sid: Optional[str] = None, workspace_id: Optional[str] = None) -> bool:
    """Cek apakah ada sesi AI lain yang masih berstatus 'running' (opsional per workspace)."""
    target_ws = (workspace_id or "").strip() if workspace_id is not None else None
    for d in ai_dir.iterdir():
        if d.is_dir() and d.name != except_sid:
            m = load_meta(d)
            if not m or m.get("status") != "running":
                continue
            if target_ws is not None and (m.get("workspace_id") or "default") != target_ws:
                continue
            return True
    return False


def build_session_handoff(sdir: Path, max_prompts: int = 4) -> str:
    """Bangun ringkasan handoff padat (0 token LLM) dari events.jsonl untuk lanjut di sesi baru."""
    meta = load_meta(sdir) or {}
    title = meta.get("title") or meta.get("prompt") or sdir.name
    prompts: list[str] = []
    last_reply_parts: list[str] = []
    ef = sdir / "events.jsonl"
    if ef.is_file():
        cur_reply: list[str] = []
        for raw in ef.read_text(errors="replace").splitlines():
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                continue
            etype = ev.get("type")
            if etype == "prompt":
                p = " ".join((ev.get("prompt") or "").split())
                if p:
                    prompts.append(p[:220] + ("…" if len(p) > 220 else ""))
                cur_reply = []
            elif etype == "stream_event":
                inner = ev.get("event") or {}
                if inner.get("type") == "content_block_delta":
                    delta = inner.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        cur_reply.append(delta["text"])
            elif etype == "result" and cur_reply:
                last_reply_parts = cur_reply
        if cur_reply and not last_reply_parts:
            last_reply_parts = cur_reply

    if not prompts and meta.get("prompt"):
        p0 = " ".join(str(meta["prompt"]).split())
        prompts.append(p0[:220] + ("…" if len(p0) > 220 else ""))

    last_reply = " ".join("".join(last_reply_parts).split())
    if len(last_reply) > 600:
        last_reply = last_reply[:600].rstrip() + "…"

    lines = [
        f"[Handoff dari sesi {sdir.name}: {title}]",
        f"- Total turns: {meta.get('messages', len(prompts))} | Tokens: {meta.get('total_tokens', 0)}",
    ]
    if prompts:
        lines.append("- Prompt terakhir user:")
        for idx, p in enumerate(prompts[-max_prompts:], 1):
            lines.append(f"  {idx}. {p}")
    if last_reply:
        lines.append(f"- Ringkasan jawaban terakhir AI: {last_reply}")
    lines.append("- Lanjutkan task di atas dengan efisien; cek `docs/tracker/HANDOFF.md` & `PROGRESS.md` bila perlu konteks repo.")
    return "\n".join(lines)


def should_auto_handoff(meta: Optional[dict], has_resume: bool) -> tuple[bool, str]:
    """Return (should_compact, reason) when an ongoing session exceeds token or turn thresholds."""
    if not has_resume or not isinstance(meta, dict):
        return False, ""
    tokens = int(meta.get("total_tokens") or 0)
    if AI_AUTO_HANDOFF_TOKENS > 0 and tokens >= AI_AUTO_HANDOFF_TOKENS:
        return True, f"tokens ({tokens:,} >= {AI_AUTO_HANDOFF_TOKENS:,})"
    turns_since = int(meta.get("messages") or 0) - int(meta.get("last_handoff_turn") or 0)
    if AI_AUTO_HANDOFF_TURNS > 0 and turns_since >= AI_AUTO_HANDOFF_TURNS:
        return True, f"turns ({turns_since} >= {AI_AUTO_HANDOFF_TURNS})"
    return False, ""


def _collect_turn_runs(
    runs_dir: Optional[Path],
    started: float,
    workspace_id: str,
    limit: int = 5,
) -> list[dict]:
    """Collect test runs created during this AI turn for inline report cards."""
    if not runs_dir or not runs_dir.is_dir():
        return []
    found: list[dict] = []
    for d in sorted(runs_dir.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        meta = load_meta(d)
        if not meta:
            continue
        if meta.get("workspace_id", "default") != workspace_id:
            continue
        run_ts = float(meta.get("started") or 0) or d.stat().st_mtime
        if run_ts < started - 1.0:
            continue
        found.append({
            "id": meta.get("id") or d.name,
            "status": meta.get("status", "unknown"),
            "passed": meta.get("passed", 0),
            "failed": meta.get("failed", 0),
            "errors": meta.get("errors", 0),
            "total": meta.get("total", 0),
            "duration": meta.get("duration", 0),
            "tests": meta.get("tests") or [],
        })
        if len(found) >= limit:
            break
    return found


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
    approval_mode: str = "auto",
) -> None:
    """Eksekusi satu turn sesi agy secara non-interaktif dan simpan log + metadata."""
    buf = ai_live[sid]
    media = media or []
    meta0 = load_meta(sdir) or {}
    title_thr = None
    if not meta0.get("title") and prompt.strip():
        title_thr = threading.Thread(
            target=generate_title,
            args=(sdir, meta0.get("prompt") or prompt, root_dir, runs_dir),
            daemon=True,
        )
        title_thr.start()

    sys_ctx = cms.get_system_prompt(AI_HARNESS_CONTEXT)
    ws_ctx = build_workspace_context(workspace_id)
    combined_ctx = f"{sys_ctx}\n\n{ws_ctx}" if ws_ctx else sys_ctx
    ctx_hash = hashlib.sha256(combined_ctx.encode()).hexdigest()[:12]

    do_handoff, handoff_reason = should_auto_handoff(meta0, bool(resume))
    auto_handoff_ev = None
    handoff_ctx = ""
    if do_handoff:
        handoff_ctx = build_session_handoff(sdir)
        resume = None
        auto_handoff_ev = {
            "type": "auto_handoff",
            "reason": handoff_reason,
            "prev_tokens": int(meta0.get("total_tokens") or 0),
            "prev_turns": int(meta0.get("messages") or 0),
        }

    full_prompt = with_media(prompt, media, media_dir)
    if do_handoff and full_prompt.strip():
        full_prompt = f"{handoff_ctx}\n\n[Latest user message]\n{full_prompt}"
    if full_prompt.strip() and (not resume or meta0.get("ctx_hash") != ctx_hash):
        full_prompt = f"{full_prompt}\n\n{combined_ctx}"
    if run_id and runs_dir is not None:
        ctx = build_run_context(runs_dir, run_id)
        if ctx:
            full_prompt = f"{full_prompt}\n\n{ctx}"

    provider = resolve_provider()
    started = time.time()
    session_cwd = prepare_workspace_cwd(root_dir, workspace_id)

    if provider == "openrouter":
        or_user_prompt = with_media(prompt, media, media_dir)
        if do_handoff and or_user_prompt.strip():
            or_user_prompt = f"{handoff_ctx}\n\n[Latest user message]\n{or_user_prompt}"
        if run_id and runs_dir is not None:
            rctx = build_run_context(runs_dir, run_id)
            if rctx:
                or_user_prompt = f"{or_user_prompt}\n\n{rctx}"

        with open(sdir / "events.jsonl", "a") as ef:
            if auto_handoff_ev:
                buf["lines"].append(auto_handoff_ev)
                ef.write(json.dumps(auto_handoff_ev, ensure_ascii=False) + "\n")
            ef.write(json.dumps({
                "type": "prompt",
                "prompt": prompt,
                "media": [{"stored": m} for m in media],
            }, ensure_ascii=False) + "\n")
            ef.flush()

            def _emit_or(ev: dict) -> None:
                if ev.get("type") == "result":
                    turn_runs = _collect_turn_runs(runs_dir, started, workspace_id)
                    if turn_runs:
                        ev["runs"] = turn_runs
                buf["lines"].append(ev)
                ef.write(json.dumps(ev, ensure_ascii=False) + "\n")
                ef.flush()

            status, result, turn_tokens, cost_usd, num_turns, error_detail = openrouter_runner.run_openrouter_turn(
                sid=sid,
                sdir=sdir,
                system_ctx=combined_ctx,
                user_prompt=or_user_prompt,
                model=model,
                resume=bool(resume),
                do_handoff=do_handoff,
                root_dir=root_dir,
                session_cwd=session_cwd,
                workspace_id=workspace_id,
                buf=buf,
                emit=_emit_or,
                max_turns=AI_MAX_TURNS,
                max_tokens_per_turn=AI_MAX_TOKENS_PER_TURN,
                approval_mode=approval_mode,
            )

        if ai_live.get(sid) is not buf:
            return
        if title_thr:
            title_thr.join(timeout=15)
        old = load_meta(sdir) or {}
        used_model = result.get("model") or openrouter_runner.resolve_openrouter_model(model)
        if turn_tokens:
            subscription.record_token_usage(workspace_id, turn_tokens, model=used_model)
        new_messages = (old.get("messages") or 0) + 1
        meta = {
            "id": sid,
            "workspace_id": old.get("workspace_id") or workspace_id,
            "prompt": old.get("prompt") or prompt or "(lampiran)",
            "title": old.get("title") or "",
            "messages": new_messages,
            "provider": "openrouter",
            "model": used_model,
            "claude_session_id": result.get("session_id"),
            "started": old.get("started", started),
            "last_active": time.time(),
            "duration": round((result.get("duration_ms") or 0) / 1000, 2)
                        or round(time.time() - started, 2),
            "status": status,
            **({"error_detail": error_detail} if error_detail else {}),
            "total_tokens": turn_tokens if do_handoff else ((old.get("total_tokens") or 0) + turn_tokens),
            "cost_usd": round(float(old.get("cost_usd") or 0.0) + cost_usd, 6),
            "num_turns": (old.get("num_turns") or 0) + num_turns,
            "ctx_hash": ctx_hash,
            "last_handoff_turn": new_messages if do_handoff else int(old.get("last_handoff_turn") or 0),
            "handoff_count": int(old.get("handoff_count") or 0) + (1 if do_handoff else 0),
        }
        (sdir / "meta.json").write_text(json.dumps(meta, indent=2))
        buf["done"] = True
        return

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

    result: dict = {}
    observed_tokens = 0
    adapter = AgyStreamAdapter(root_dir, model)
    with open(sdir / "events.jsonl", "a") as ef, open(sdir / "stderr.log", "a") as sf:
        if auto_handoff_ev:
            buf["lines"].append(auto_handoff_ev)
            ef.write(json.dumps(auto_handoff_ev, ensure_ascii=False) + "\n")
        ef.write(json.dumps({
            "type": "prompt",
            "prompt": prompt,
            "media": [{"stored": m} for m in media],
        }, ensure_ascii=False) + "\n")
        ef.flush()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=session_cwd,
                env=build_workspace_env(os.environ, root_dir, workspace_id, session_cwd),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
        except OSError as exc:
            err_ev = {"type": "result", "subtype": "error", "error": f"Failed to start {AGY_BIN}: {exc}"}
            buf["lines"].append(err_ev)
            ef.write(json.dumps(err_ev, ensure_ascii=False) + "\n")
            ef.flush()
            old = load_meta(sdir) or {}
            old.update({"status": "error", "error_detail": str(exc), "last_active": time.time()})
            (sdir / "meta.json").write_text(json.dumps(old, indent=2))
            buf["done"] = True
            return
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
            violation = check_raw_event(raw, workspace_id, root_dir, session_cwd)
            if violation:
                sf.write(f"[scope_guard] {violation}\n")
                sf.flush()
                buf["scope_blocked"] = violation
                _kill_proc_tree(proc, signal.SIGKILL)
                break
            ev_tokens = _extract_usage_tokens(raw)
            if ev_tokens > observed_tokens:
                observed_tokens = ev_tokens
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
            if res_ev is not None:
                turn_runs = _collect_turn_runs(runs_dir, started, workspace_id)
                if turn_runs:
                    res_ev["runs"] = turn_runs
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
            if AI_MAX_TOKENS_PER_TURN > 0 and observed_tokens >= AI_MAX_TOKENS_PER_TURN and res_ev is None:
                sf.write(f"[cut] sesi diputus: batas token per turn ({observed_tokens} >= {AI_MAX_TOKENS_PER_TURN})\n")
                sf.flush()
                buf["token_cut"] = True
                _kill_proc_tree(proc, signal.SIGKILL)
                break
            # interupsi halus: tunggu action/tool yang berjalan selesai dulu
            if buf.get("interrupt") and not running_tools and res_ev is None:
                buf["stopped"] = True
                _kill_proc_tree(proc, signal.SIGTERM)
                break
        proc.wait()
        buf.pop("proc", None)
        _kill_proc_tree(proc, signal.SIGTERM)
        if buf.get("scope_blocked") and not result:
            stop_ev = {
                "type": "result",
                "subtype": "error",
                "error": f"Blocked by QA Scope Guard: {buf['scope_blocked']}",
                "duration_ms": round((time.time() - started) * 1000),
            }
            buf["lines"].append(stop_ev)
            ef.write(json.dumps(stop_ev, ensure_ascii=False) + "\n")
            ef.flush()
        elif not result and (buf.get("stopped") or turns >= AI_MAX_TURNS or buf.get("token_cut")):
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
    cut = (turns >= AI_MAX_TURNS or bool(buf.get("token_cut"))) and not result
    turn_tokens = max((result.get("usage") or {}).get("total_tokens") or 0, observed_tokens)
    if turn_tokens:
        subscription.record_token_usage(workspace_id, turn_tokens)
    new_messages = (old.get("messages") or 0) + 1
    meta = {
        "id": sid,
        "workspace_id": old.get("workspace_id") or workspace_id,
        "prompt": old.get("prompt") or prompt or "(lampiran)",
        "title": old.get("title") or "",
        "messages": new_messages,
        "claude_session_id": result.get("session_id") if do_handoff else (result.get("session_id") or old.get("claude_session_id")),
        "started": old.get("started", started),
        "last_active": time.time(),
        "duration": round((result.get("duration_ms") or 0) / 1000, 2)
                    or round(time.time() - started, 2),
        "status": "stopped" if stopped else ("cut" if cut else (
                  "done" if proc.returncode == 0 and result.get("subtype") == "success"
                  else "error")),
        **({"error_detail": buf["scope_blocked"]} if buf.get("scope_blocked") else {}),
        "total_tokens": turn_tokens if do_handoff else (turn_tokens or old.get("total_tokens") or 0),
        "num_turns": (old.get("num_turns") or 0) + (result.get("num_turns") or 0),
        "ctx_hash": ctx_hash,
        "last_handoff_turn": new_messages if do_handoff else int(old.get("last_handoff_turn") or 0),
        "handoff_count": int(old.get("handoff_count") or 0) + (1 if do_handoff else 0),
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
        pending = buf.get("pending_approval")
        if isinstance(pending, dict) and hasattr(pending.get("event"), "set"):
            pending["event"].set()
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
