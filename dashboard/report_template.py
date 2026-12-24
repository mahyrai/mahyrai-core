"""Generator HTML report standalone yang ringan untuk preview localhost & attachment email."""
import html
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

_WIB = timezone(timedelta(hours=7))


def _parse_log(log_text: str) -> tuple[dict, list[dict]]:
    """Ekstrak info device dan daftar hasil [TC] dari output.log."""
    dev = {}
    m_dev = re.search(
        r"\[device\]\s+platform=([^\s|]+)\s*\|\s*model=([^\s|]+)\s*\|\s*udid=([^\s|]+)",
        log_text,
    )
    if m_dev:
        dev = {"platform": m_dev.group(1), "model": m_dev.group(2), "udid": m_dev.group(3)}

    tcs: list[dict] = []
    for line in log_text.splitlines():
        m = re.search(
            r"\[TC\]\s+([A-Z0-9-]+)\s*\|\s*Expected:\s*(.*?)\s*\|\s*Result:\s*(PASS|FAIL|SKIP)(.*)",
            line,
            re.IGNORECASE,
        )
        if m:
            tcs.append({
                "code": m.group(1),
                "expected": m.group(2).strip(),
                "status": m.group(3).upper(),
                "detail": m.group(4).strip(" ()"),
            })
    return dev, tcs


def build_run_report_html(
    run_dir: Path,
    suite_title: str = "",
    policy: dict | None = None,
) -> str:
    """Bangun dokumen HTML report ringkas dari folder run (untuk preview localhost)."""
    pol = {"log": True, "screenshot": True, "video": True, **(policy or {})}
    run_id = run_dir.name
    meta_path = run_dir / "meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
    log_path = run_dir / "output.log"
    log_text = log_path.read_text(errors="replace") if log_path.is_file() else ""

    dev, tcs = _parse_log(log_text)
    status = str(meta.get("status") or "done").upper()
    is_pass = status == "PASSED"
    code = meta.get("code") or run_id
    title = suite_title or code
    platform = (dev.get("platform") or "Android").upper()
    device_name = dev.get("model") or dev.get("udid") or meta.get("caps") or "-"
    dur = f"{meta['duration']}s" if meta.get("duration") is not None else "-"

    started = meta.get("started")
    dt = datetime.fromtimestamp(started, _WIB) if started else datetime.now(_WIB)
    date_str = dt.strftime("%d %b %Y, %H:%M WIB")

    total = len(tcs) or meta.get("total") or 1
    passed = sum(1 for t in tcs if t["status"] == "PASS") if tcs else (meta.get("passed") or (1 if is_pass else 0))
    failed = max(0, total - passed)
    pct = round((passed / total) * 100) if total else 0

    ev_dir = run_dir / "evidence"
    videos, images = [], []
    if ev_dir.is_dir():
        for f in sorted(ev_dir.iterdir()):
            if not f.is_file() or ".email." in f.name:
                continue
            ext = f.suffix.lower()
            url = f"/api/runs/{run_id}/evidence/{f.name}"
            if ext == ".mp4" and pol["video"]:
                videos.append({"name": f.name, "url": url})
            elif ext in (".png", ".jpg", ".jpeg", ".webp") and pol["screenshot"]:
                images.append({"name": f.name, "url": url, "val": f.name.startswith("VAL_")})

    tc_rows = "".join(
        f"""<tr>
          <td class="num">{i}</td>
          <td class="code">{html.escape(t['code'])}</td>
          <td>{html.escape(t['expected'])}{f"<div class='sub'>{html.escape(t['detail'])}</div>" if t['detail'] else ""}</td>
          <td class="st {'ok' if t['status'] == 'PASS' else 'bad'}">{html.escape(t['status'])}</td>
        </tr>"""
        for i, t in enumerate(tcs, 1)
    ) or f"<tr><td class='num'>1</td><td class='code'>{html.escape(code)}</td><td>{html.escape(title)}</td><td class='st {'ok' if is_pass else 'bad'}'>{html.escape(status)}</td></tr>"

    vid_empty = "<div class='empty'>Tidak ada rekaman video.</div>" if pol["video"] else "<div class='empty'>Video report tidak aktif pada tier ini.</div>"
    vid_html = "".join(
        f"<video controls playsinline preload='metadata' src='{html.escape(v['url'])}'></video>"
        for v in videos
    ) or vid_empty

    img_empty = "<div class='empty'>Tidak ada screenshot.</div>" if pol["screenshot"] else "<div class='empty'>Screenshot report tidak aktif pada tier ini.</div>"
    img_html = "".join(
        f"""<a href="{html.escape(im['url'])}" class="shot" title="{html.escape(im['name'])}">
          <img loading="lazy" src="{html.escape(im['url'])}" alt="{html.escape(im['name'])}">
          <span>{'VALIDASI · ' if im['val'] else ''}{html.escape(im['name'])}</span>
        </a>"""
        for im in images
    ) or img_empty

    badge_cls = "ok" if is_pass else "bad"
    return f"""<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(platform)} - {html.escape(title)} | mahyrAI Report</title>
<style>
  :root{{--bg:#f8fafc;--card:#fff;--bd:#e2e8f0;--fg:#0f172a;--mut:#64748b;--ok:#059669;--bad:#dc2626}}
  *{{box-sizing:border-box}}
  body{{margin:0;padding:20px;background:var(--bg);color:var(--fg);font:13px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
  .wrap{{max-width:960px;margin:0 auto;display:grid;gap:14px}}
  .card{{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px}}
  .head{{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}}
  .brand{{font-size:12px;color:var(--mut);margin-bottom:4px}}
  h1{{margin:0;font-size:17px;font-weight:700}}
  .meta{{font-size:12px;color:var(--mut);margin-top:4px;display:flex;gap:14px;flex-wrap:wrap}}
  .pill{{padding:4px 12px;border-radius:999px;font-size:12px;font-weight:700;color:#fff;background:var(--ok)}}
  .pill.bad{{background:var(--bad)}}
  .kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}}
  .kpi{{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:12px 14px}}
  .kpi .lbl{{font-size:11px;color:var(--mut);text-transform:uppercase;letter-spacing:.04em}}
  .kpi .val{{font-size:20px;font-weight:700;margin-top:2px}}
  .kpi .val.ok{{color:var(--ok)}}
  table{{width:100%;border-collapse:collapse;font-size:12.5px}}
  th,td{{padding:8px 10px;border-bottom:1px solid var(--bd);text-align:left;vertical-align:top}}
  th{{font-size:11px;text-transform:uppercase;color:var(--mut);background:#f8fafc}}
  td.num{{width:36px;text-align:center;color:var(--mut)}}
  td.code{{font-family:ui-monospace,SFMono-Regular,monospace;font-weight:600;white-space:nowrap}}
  td.st{{font-weight:700;text-align:center;width:72px}}
  td.st.ok{{color:var(--ok)}} td.st.bad{{color:var(--bad)}}
  .sub{{font-size:11.5px;color:var(--mut);margin-top:2px}}
  .media{{display:grid;grid-template-columns:280px 1fr;gap:14px;align-items:start}}
  video{{width:100%;border-radius:8px;background:#000;max-height:460px}}
  .gallery{{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px}}
  .shot{{display:block;text-decoration:none;color:inherit;border:1px solid var(--bd);border-radius:8px;overflow:hidden;background:#fff}}
  .shot img{{width:100%;aspect-ratio:9/16;object-fit:cover;display:block}}
  .shot span{{display:block;padding:5px 7px;font-size:10.5px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
  details summary{{cursor:pointer;font-weight:600;color:var(--mut);font-size:12px}}
  pre{{margin:10px 0 0;padding:12px;background:#0f172a;color:#e2e8f0;border-radius:8px;overflow:auto;max-height:320px;font-size:11.5px;line-height:1.45}}
  .empty{{color:var(--mut);font-size:12px;padding:12px 0}}
  .lbx{{display:none;position:fixed;inset:0;background:rgba(0,0,0,.9);z-index:999;align-items:center;justify-content:center;cursor:zoom-out}}
  .lbx.on{{display:flex}}
  .lbx img{{max-width:94vw;max-height:94vh;border-radius:8px}}
  @media(max-width:720px){{.kpis{{grid-template-columns:repeat(2,1fr)}}.media{{grid-template-columns:1fr}}}}
</style>
</head>
<body>
<div class="wrap">
  <div class="card head">
    <div>
      <div class="brand"><strong>mahyrAI</strong> · Execution Report · {html.escape(date_str)}</div>
      <h1>{html.escape(platform)} — {html.escape(title)}</h1>
      <div class="meta">
        <span>Device: <strong>{html.escape(device_name)}</strong></span>
        <span>Run ID: <code>{html.escape(run_id)}</code></span>
        <span>Duration: <strong>{html.escape(dur)}</strong></span>
      </div>
    </div>
    <span class="pill {badge_cls}">{html.escape(status)} · {pct}%</span>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="lbl">Executed</div><div class="val">{total}</div></div>
    <div class="kpi"><div class="lbl">Passed</div><div class="val ok">{passed}</div></div>
    <div class="kpi"><div class="lbl">Failed</div><div class="val">{failed}</div></div>
    <div class="kpi"><div class="lbl">Duration</div><div class="val">{html.escape(dur)}</div></div>
  </div>

  <div class="card" style="padding:0;overflow:hidden">
    <table>
      <thead><tr><th style="text-align:center">#</th><th>Test Case</th><th>Expected &amp; Result</th><th style="text-align:center">Status</th></tr></thead>
      <tbody>{tc_rows}</tbody>
    </table>
  </div>

  <div class="media">
    <div class="card"><div class="lbl" style="font-size:11px;color:var(--mut);margin-bottom:8px;font-weight:700">VIDEO RECORDING</div>{vid_html}</div>
    <div class="card"><div class="lbl" style="font-size:11px;color:var(--mut);margin-bottom:8px;font-weight:700">SCREENSHOTS ({len(images)})</div><div class="gallery">{img_html}</div></div>
  </div>

  <div class="card">
    <details>
      <summary>Console Log ({len(log_text.splitlines())} baris)</summary>
      <pre>{html.escape(log_text) if pol["log"] else "Console log dinonaktifkan oleh kebijakan reporting."}</pre>
    </details>
  </div>
</div>
<div class="lbx" id="lbx" onclick="this.className='lbx'"><img id="lbxImg" alt="zoom"></div>
<script>
document.querySelectorAll('.gallery a').forEach(a=>a.onclick=e=>{{e.preventDefault();document.getElementById('lbxImg').src=a.href;document.getElementById('lbx').className='lbx on'}});
document.addEventListener('keydown',e=>{{if(e.key==='Escape')document.getElementById('lbx').className='lbx'}});
</script>
</body>
</html>"""
