"""Lightweight stdlib client for GitHub Actions CI status and manual dispatch."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Optional

_CACHE_TTL_IDLE_S = 15.0
_CACHE_TTL_ACTIVE_S = 4.0
_TOKEN_TTL_S = 300.0
_REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
_REPO_REMOTE_RE = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$")

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_GH_TS_RE = re.compile(r"^\ufeff?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?")
_PYTEST_ITEM_RE = re.compile(
    r"^((?:unit_tests|self_tests|tests)/[^\s:]+::[^\s]+)\s+(PASSED|FAILED|SKIPPED|ERROR)\b"
)
_PYTEST_SUMMARY_RE = re.compile(r"=+\s+(.+?\b(?:passed|failed|error|errors|skipped)\b.+?)\s+=+")
_IGNORED_STEP_NAMES = {"Set up job", "Complete job"}

_RUNS_CACHE: dict[tuple[str, str, int], tuple[float, dict]] = {}
_COMPLETED_JOBS_CACHE: dict[tuple[str, int], list[dict]] = {}
_JOB_LOGS_CACHE: dict[tuple[str, int], tuple[float, dict]] = {}
_LOG_CACHE_TTL_S = 300.0
_TOKEN_CACHE: tuple[float, str] = (0.0, "")


def clear_cache() -> None:
    """Clear cached CI runs, completed jobs, and job logs."""
    _RUNS_CACHE.clear()
    _COMPLETED_JOBS_CACHE.clear()
    _JOB_LOGS_CACHE.clear()


class _NoAuthCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """Strip Authorization header when redirecting off api.github.com (e.g. to Azure Blob logs)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and "api.github.com" not in newurl:
            new_req.remove_header("Authorization")
            new_req.headers.pop("Authorization", None)
            new_req.unredirected_hdrs.pop("Authorization", None)
        return new_req


def resolve_repo() -> str:
    env_repo = (os.environ.get("GITHUB_REPO") or "").strip()
    if env_repo:
        return env_repo
    try:
        out = subprocess.check_output(
            ["git", "remote", "get-url", "origin"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        ).strip()
        m = _REPO_REMOTE_RE.search(out)
        if m:
            return m.group(1)
    except Exception:
        pass
    return "mahyrai/mahyrai-core"


def resolve_workflow() -> str:
    return (os.environ.get("GITHUB_CI_WORKFLOW") or "ci.yml").strip() or "ci.yml"


def resolve_staging_workflow() -> str:
    return (os.environ.get("GITHUB_STAGING_WORKFLOW") or "deploy-staging.yml").strip() or "deploy-staging.yml"


def resolve_production_workflow() -> str:
    return (os.environ.get("GITHUB_PRODUCTION_WORKFLOW") or "deploy-production.yml").strip() or "deploy-production.yml"


def resolve_token() -> str:
    global _TOKEN_CACHE
    env_tok = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    now = time.monotonic()
    if now < _TOKEN_CACHE[0]:
        return _TOKEN_CACHE[1]
    tok = ""
    try:
        tok = subprocess.check_output(
            ["gh", "auth", "token"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        ).strip()
    except Exception:
        tok = ""
    _TOKEN_CACHE = (now + _TOKEN_TTL_S, tok)
    return tok


def _github_request(
    url: str,
    *,
    method: str = "GET",
    token: str = "",
    payload: Optional[dict] = None,
    timeout: int = 8,
) -> tuple[int, dict]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "mahyrai-cms",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace").strip()
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"message": raw[:200]}
        return exc.code, parsed


def _parse_iso(ts: Optional[str]) -> Optional[float]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _duration_s(start_iso: Optional[str], end_iso: Optional[str]) -> Optional[int]:
    t0 = _parse_iso(start_iso)
    t1 = _parse_iso(end_iso)
    if t0 is None or t1 is None or t1 < t0:
        return None
    return int(round(t1 - t0))


def _fetch_jobs(repo: str, run_id: int, token: str) -> list[dict]:
    url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?per_page=10"
    try:
        code, body = _github_request(url, token=token, timeout=6)
    except Exception:
        return []
    if code != 200 or not isinstance(body, dict):
        return []
    jobs = []
    for j in body.get("jobs") or []:
        steps = []
        for s in j.get("steps") or []:
            sname = str(s.get("name") or "")
            if sname in _IGNORED_STEP_NAMES or sname.startswith("Post "):
                continue
            steps.append({
                "number": s.get("number"),
                "name": sname,
                "status": s.get("status") or "",
                "conclusion": s.get("conclusion") or "",
                "duration_s": _duration_s(s.get("started_at"), s.get("completed_at")),
            })
        jobs.append({
            "id": j.get("id"),
            "name": j.get("name") or "job",
            "status": j.get("status") or "",
            "conclusion": j.get("conclusion") or "",
            "duration_s": _duration_s(j.get("started_at"), j.get("completed_at")),
            "html_url": j.get("html_url") or "",
            "steps": steps,
        })
    return jobs


def _github_get_text(url: str, *, token: str = "", timeout: int = 12) -> tuple[int, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "mahyrai-cms",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener(_NoAuthCrossHostRedirect())
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def parse_pytest_log(raw_text: str) -> dict:
    """Parse GitHub Actions job log text for pytest items, summary, and clean log tail."""
    cleaned_lines: list[str] = []
    tests: list[dict] = []
    summary = ""
    session_start_idx = -1

    for raw_line in (raw_text or "").splitlines():
        line = _ANSI_RE.sub("", raw_line)
        line = _GH_TS_RE.sub("", line).rstrip("\r")
        cleaned_lines.append(line)

        stripped = line.strip()
        if session_start_idx < 0 and "test session starts" in stripped:
            session_start_idx = len(cleaned_lines) - 1

        m_item = _PYTEST_ITEM_RE.match(stripped)
        if m_item:
            nodeid, outcome = m_item.group(1), m_item.group(2)
            file_part, test_part = nodeid.split("::", 1)
            tests.append({
                "nodeid": nodeid,
                "file": file_part,
                "test": test_part,
                "outcome": outcome,
            })

        m_sum = _PYTEST_SUMMARY_RE.search(stripped)
        if m_sum:
            summary = m_sum.group(1).strip()

    passed = sum(1 for t in tests if t["outcome"] == "PASSED")
    failed = sum(1 for t in tests if t["outcome"] in ("FAILED", "ERROR"))
    skipped = sum(1 for t in tests if t["outcome"] == "SKIPPED")

    if session_start_idx >= 0:
        tail_lines = cleaned_lines[session_start_idx:][-120:]
    else:
        tail_lines = cleaned_lines[-80:]

    step_snippets: dict[str, str] = {}
    for key, marker in (
        ("syntax", "##[group]Run python -m py_compile"),
        ("hygiene", "##[group]Run FORBIDDEN=$(git ls-files"),
        ("lint", "##[group]Run ruff check"),
        ("security", "##[group]Run python - <<'PY'"),
        ("build", "##[group]Run docker build"),
        ("smoke", "##[group]Run docker run -d"),
        ("backup", "[prod:backup]"),
        ("pull", "[prod:pull]"),
        ("restart", "[prod:restart]"),
        ("prod_smoke", "[prod:smoke]"),
    ):
        start_i = next((i for i, ln in enumerate(cleaned_lines) if marker in ln), -1)
        if start_i >= 0:
            buf: list[str] = []
            for ln in cleaned_lines[start_i:start_i + 65]:
                if buf and ln.startswith("##[group]"):
                    break
                buf.append(ln)
            step_snippets[key] = "\n".join(buf)

    if "connect" not in step_snippets:
        for marker in (
            "##[group]Run mkdir -p ~/.ssh",
            "##[group]Run MISSING=\"\"",
            "tailscale/github-action",
        ):
            start_i = next((i for i, ln in enumerate(cleaned_lines) if marker in ln), -1)
            if start_i >= 0:
                buf = []
                for ln in cleaned_lines[start_i:start_i + 65]:
                    if buf and ln.startswith("##[group]"):
                        break
                    buf.append(ln)
                step_snippets["connect"] = "\n".join(buf)
                break

    return {
        "summary": summary,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "total": len(tests),
        "tests": tests,
        "log_tail": "\n".join(tail_lines),
        "step_snippets": step_snippets,
    }


def fetch_job_logs(job_id: int) -> dict:
    """Fetch and parse GitHub Actions job logs (pytest results + clean tail), cached 5 min."""
    repo = resolve_repo()
    key = (repo, int(job_id))
    now = time.monotonic()
    if key in _JOB_LOGS_CACHE:
        ts, cached_payload = _JOB_LOGS_CACHE[key]
        if now - ts < _LOG_CACHE_TTL_S:
            return {**cached_payload, "cached": True}

    token = resolve_token()
    url = f"https://api.github.com/repos/{repo}/actions/jobs/{int(job_id)}/logs"
    try:
        code, raw = _github_get_text(url, token=token, timeout=12)
    except Exception as exc:
        return {"ok": False, "job_id": int(job_id), "error": f"Failed to reach GitHub logs: {exc}"}

    if code in (401, 403, 404) and not token:
        return {
            "ok": False,
            "job_id": int(job_id),
            "error": "Set GITHUB_TOKEN in .env (or sign in via gh auth login) to view job logs.",
        }
    if code != 200:
        return {"ok": False, "job_id": int(job_id), "error": f"GitHub logs HTTP {code}"}

    parsed = parse_pytest_log(raw)
    payload = {"ok": True, "job_id": int(job_id), "cached": False, **parsed}
    _JOB_LOGS_CACHE[key] = (now, payload)
    return payload


def fetch_ci_runs(limit: int = 10, refresh: bool = False) -> dict:
    limit = max(1, min(int(limit or 10), 25))
    repo = resolve_repo()
    workflow = resolve_workflow()
    key = (repo, workflow, limit)
    now = time.monotonic()

    if not refresh and key in _RUNS_CACHE:
        ts, cached_payload = _RUNS_CACHE[key]
        has_active = any(r.get("status") != "completed" for r in (cached_payload.get("runs") or []))
        ttl = _CACHE_TTL_ACTIVE_S if has_active else _CACHE_TTL_IDLE_S
        if now - ts < ttl:
            return {**cached_payload, "cached": True}

    token = resolve_token()
    url = f"https://api.github.com/repos/{repo}/actions/runs?per_page={limit}"
    try:
        code, body = _github_request(url, token=token, timeout=8)
    except Exception as exc:
        return {
            "ok": False,
            "configured": bool(token),
            "repo": repo,
            "workflow": workflow,
            "runs": [],
            "error": f"Failed to reach GitHub API: {exc}",
        }

    if code in (401, 403, 404) and not token:
        return {
            "ok": False,
            "configured": False,
            "repo": repo,
            "workflow": workflow,
            "runs": [],
            "error": "Set GITHUB_TOKEN in .env (or sign in via gh auth login) to view private repo CI runs.",
        }
    if code != 200:
        msg = (body.get("message") if isinstance(body, dict) else "") or f"GitHub API returned HTTP {code}"
        return {
            "ok": False,
            "configured": bool(token),
            "repo": repo,
            "workflow": workflow,
            "runs": [],
            "error": f"GitHub API HTTP {code}: {msg}",
        }

    raw_runs = (body.get("workflow_runs") or []) if isinstance(body, dict) else []
    jobs_by_run: dict[int, list[dict]] = {}
    job_targets: list[tuple[int, bool]] = []
    for r in raw_runs:
        rid = r.get("id")
        if not rid:
            continue
        rid_i = int(rid)
        is_done = r.get("status") == "completed"
        if is_done and (repo, rid_i) in _COMPLETED_JOBS_CACHE:
            jobs_by_run[rid_i] = _COMPLETED_JOBS_CACHE[(repo, rid_i)]
        else:
            job_targets.append((rid_i, is_done))

    if job_targets:
        with ThreadPoolExecutor(max_workers=min(8, len(job_targets))) as pool:
            futs = {rid_i: (is_done, pool.submit(_fetch_jobs, repo, rid_i, token)) for rid_i, is_done in job_targets}
            for rid_i, (is_done, fut) in futs.items():
                try:
                    fetched = fut.result()
                    jobs_by_run[rid_i] = fetched
                    if is_done and fetched:
                        _COMPLETED_JOBS_CACHE[(repo, rid_i)] = fetched
                except Exception:
                    jobs_by_run[rid_i] = []

    runs = []
    for r in raw_runs:
        run_id = r.get("id")
        head_commit = r.get("head_commit") or {}
        commit_msg = str(head_commit.get("message") or "").splitlines()[0][:90] if head_commit.get("message") else ""
        start_at = r.get("run_started_at") or r.get("created_at")
        end_at = r.get("updated_at") if r.get("status") == "completed" else None
        jobs = jobs_by_run.get(int(run_id), []) if run_id else []
        runs.append({
            "id": run_id,
            "name": r.get("name") or "CI",
            "status": r.get("status") or "",
            "conclusion": r.get("conclusion") or "",
            "branch": r.get("head_branch") or "",
            "sha": str(r.get("head_sha") or "")[:7],
            "commit_message": commit_msg,
            "event": r.get("event") or "",
            "created_at": r.get("created_at") or "",
            "duration_s": _duration_s(start_at, end_at),
            "html_url": r.get("html_url") or "",
            "jobs": jobs,
        })

    payload = {
        "ok": True,
        "configured": True,
        "repo": repo,
        "workflow": workflow,
        "cached": False,
        "fetched_at": int(time.time()),
        "runs": runs,
        "promotion": compute_promotion_state(runs, branch="master"),
    }
    _RUNS_CACHE[key] = (now, payload)
    return payload


class PromotionGateError(RuntimeError):
    """Raised when a deploy violates the Staging -> Production promotion gate."""


def _is_staging_deploy_run(run: dict) -> bool:
    name = str(run.get("name") or "").lower()
    return "deploy" in name and "staging" in name


def _is_production_deploy_run(run: dict) -> bool:
    name = str(run.get("name") or "").lower()
    return "deploy" in name and "prod" in name


def compute_promotion_state(runs: list[dict], branch: str = "master") -> dict:
    """Compute Staging/Production deploy button eligibility for the latest SHA on branch."""
    branch_runs = [r for r in (runs or []) if (r.get("branch") or "") == branch]
    target_sha = next((str(r.get("sha") or "") for r in branch_runs if r.get("sha")), "")
    deploy_running = any(
        (_is_staging_deploy_run(r) or _is_production_deploy_run(r)) and r.get("status") != "completed"
        for r in branch_runs
    )
    staging_passed = bool(target_sha) and any(
        _is_staging_deploy_run(r)
        and r.get("sha") == target_sha
        and r.get("status") == "completed"
        and r.get("conclusion") == "success"
        for r in branch_runs
    )
    prod_passed = bool(target_sha) and any(
        _is_production_deploy_run(r)
        and r.get("sha") == target_sha
        and r.get("status") == "completed"
        and r.get("conclusion") == "success"
        for r in branch_runs
    )

    if deploy_running:
        can_staging, can_prod = False, False
        staging_reason = "A deploy workflow is currently running."
        prod_reason = "A deploy workflow is currently running."
    elif not target_sha:
        can_staging, can_prod = True, False
        staging_reason = f"Deploy latest {branch} to Staging."
        prod_reason = f"Run Deploy Staging on {branch} first."
    elif prod_passed:
        can_staging, can_prod = False, False
        staging_reason = f"Staging already deployed for {target_sha}."
        prod_reason = f"Production already deployed for {target_sha}."
    elif staging_passed:
        can_staging, can_prod = False, True
        staging_reason = f"Staging already deployed for {target_sha}."
        prod_reason = f"Promote {target_sha} from Staging to Production."
    else:
        can_staging, can_prod = True, False
        staging_reason = f"Deploy {target_sha} to Staging."
        prod_reason = f"Run Deploy Staging for {target_sha} first."

    return {
        "branch": branch,
        "target_sha": target_sha,
        "staging_passed": staging_passed,
        "prod_passed": prod_passed,
        "deploy_running": deploy_running,
        "can_deploy_staging": can_staging,
        "can_deploy_production": can_prod,
        "staging_reason": staging_reason,
        "production_reason": prod_reason,
    }


def enforce_promotion_gate(target: str, ref: str = "master") -> dict:
    """Verify the Staging -> Production promotion gate against latest GitHub runs."""
    res = fetch_ci_runs(limit=15, refresh=True)
    if not res.get("ok"):
        if target == "production":
            raise PromotionGateError("Cannot verify Staging status before Production deploy.")
        return {}
    promo = compute_promotion_state(res.get("runs") or [], branch=ref)
    if target == "staging" and not promo["can_deploy_staging"]:
        raise PromotionGateError(promo["staging_reason"])
    if target == "production" and not promo["can_deploy_production"]:
        raise PromotionGateError(promo["production_reason"])
    return promo


def dispatch_workflow(workflow: str, ref: str = "master") -> dict:
    clean_ref = str(ref or "master").strip()
    if not clean_ref or ".." in clean_ref or not _REF_RE.match(clean_ref):
        raise ValueError(f"Invalid branch/ref name: '{clean_ref}'")

    token = resolve_token()
    if not token:
        raise PermissionError("GITHUB_TOKEN (actions:write) or gh auth login is required to trigger workflow")

    repo = resolve_repo()
    wf = str(workflow or resolve_workflow()).strip()
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/dispatches"
    try:
        code, body = _github_request(url, method="POST", token=token, payload={"ref": clean_ref}, timeout=8)
    except Exception as exc:
        raise RuntimeError(f"Failed to reach GitHub API: {exc}") from exc

    if code not in (200, 201, 204):
        msg = (body.get("message") if isinstance(body, dict) else "") or f"HTTP {code}"
        raise RuntimeError(f"GitHub dispatch failed ({code}): {msg}")

    clear_cache()
    return {"ok": True, "repo": repo, "workflow": wf, "ref": clean_ref}


def dispatch_ci_workflow(ref: str = "master") -> dict:
    return dispatch_workflow(resolve_workflow(), ref=ref)


def dispatch_staging_deploy(ref: str = "master", *, check_gate: bool = True) -> dict:
    clean_ref = str(ref or "master").strip()
    if not clean_ref or ".." in clean_ref or not _REF_RE.match(clean_ref):
        raise ValueError(f"Invalid branch/ref name: '{clean_ref}'")
    if not resolve_token():
        raise PermissionError("GITHUB_TOKEN (actions:write) or gh auth login is required to trigger workflow")
    if check_gate:
        enforce_promotion_gate("staging", ref=clean_ref)
    return dispatch_workflow(resolve_staging_workflow(), ref=clean_ref)


def dispatch_production_deploy(ref: str = "master", *, check_gate: bool = True) -> dict:
    clean_ref = str(ref or "master").strip()
    if not clean_ref or ".." in clean_ref or not _REF_RE.match(clean_ref):
        raise ValueError(f"Invalid branch/ref name: '{clean_ref}'")
    if not resolve_token():
        raise PermissionError("GITHUB_TOKEN (actions:write) or gh auth login is required to trigger workflow")
    if check_gate:
        enforce_promotion_gate("production", ref=clean_ref)
    return dispatch_workflow(resolve_production_workflow(), ref=clean_ref)
