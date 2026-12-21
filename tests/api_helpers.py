"""Helper bersama lintas produk untuk API automation: HTTP request + log request/response payload."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional


def _clip(obj: Any, limit: int = 4000) -> str:
    try:
        s = json.dumps(obj, ensure_ascii=False)
    except Exception:
        s = str(obj)
    return s if len(s) <= limit else s[:limit] + f"… ({len(s)} chars)"


def api_call(
    url: str,
    method: str = "GET",
    payload: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: int = 15,
) -> tuple[int, Any]:
    """Kirim HTTP request, selalu cetak Request & Response ke console runner, return (status, body)."""
    m_up = method.upper()
    hdrs = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "mahyrAI-pytest/1.0",
        **(headers or {}),
    }
    parsed_url = urllib.parse.urlparse(url)
    q_params = urllib.parse.parse_qs(parsed_url.query)
    req_info: dict[str, Any] = {"method": m_up, "url": url}
    if q_params:
        req_info["query"] = {k: v[0] if len(v) == 1 else v for k, v in q_params.items()}
    if headers:
        req_info["headers"] = headers
    if payload is not None:
        req_info["body"] = payload

    print(f"[step] {m_up} {url}", flush=True)
    print(f"[api-req] {_clip(req_info)}", flush=True)

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=hdrs, method=m_up)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code

    ms = int((time.time() - t0) * 1000)
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        parsed = {"raw": raw}

    print(f"[api-res] HTTP {status} ({ms}ms) | {_clip(parsed)}", flush=True)
    return status, parsed
