"""Unit tests for Super-User CMS CI/CD dashboard client and API routes."""
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dashboard import app as dash_app, ci_client  # noqa: E402


def test_fetch_ci_runs_unconfigured_without_token(monkeypatch):
    ci_client.clear_cache()
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "")
    monkeypatch.setattr(
        ci_client,
        "_github_request",
        lambda url, **kw: (404, {"message": "Not Found"}),
    )

    res = ci_client.fetch_ci_runs(limit=5, refresh=True)
    assert res["ok"] is False
    assert res["configured"] is False
    assert res["repo"] == "org/demo"
    assert res["runs"] == []
    assert "GITHUB_TOKEN" in res["error"]


def test_fetch_ci_runs_parses_jobs_and_caches(monkeypatch):
    ci_client.clear_cache()
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setenv("GITHUB_CI_WORKFLOW", "ci.yml")
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "fake-token")
    calls = []

    def _fake_req(url, **kw):
        calls.append(url)
        if "/jobs" in url:
            return 200, {
                "jobs": [
                    {
                        "id": 159667485100,
                        "name": "unit-and-hygiene",
                        "status": "completed",
                        "conclusion": "success",
                        "started_at": "2026-12-24T19:30:00Z",
                        "completed_at": "2026-12-24T19:30:23Z",
                        "html_url": "https://github.com/org/demo/actions/runs/51654226100/job/159667485100",
                        "steps": [
                            {"number": 1, "name": "Set up job", "status": "completed", "conclusion": "success"},
                            {"number": 2, "name": "Checkout repository", "status": "completed", "conclusion": "success"},
                            {"number": 7, "name": "Run unit tests", "status": "completed", "conclusion": "success"},
                            {"number": 14, "name": "Post Checkout repository", "status": "completed", "conclusion": "success"},
                            {"number": 15, "name": "Complete job", "status": "completed", "conclusion": "success"},
                        ],
                    },
                    {
                        "id": 159667749162,
                        "name": "self-e2e",
                        "status": "completed",
                        "conclusion": "success",
                        "started_at": "2026-12-24T19:30:25Z",
                        "completed_at": "2026-12-24T19:31:02Z",
                        "steps": [],
                    },
                ]
            }
        return 200, {
            "workflow_runs": [
                {
                    "id": 51654226100,
                    "name": "CI",
                    "status": "completed",
                    "conclusion": "success",
                    "head_branch": "master",
                    "head_sha": "2c11099b611ec1a4",
                    "head_commit": {"message": "ci: upgrade actions\n\nmore details"},
                    "event": "push",
                    "created_at": "2026-12-24T19:30:00Z",
                    "run_started_at": "2026-12-24T19:30:00Z",
                    "updated_at": "2026-12-24T19:31:02Z",
                    "html_url": "https://github.com/org/demo/actions/runs/51654226100",
                }
            ]
        }

    monkeypatch.setattr(ci_client, "_github_request", _fake_req)

    r1 = ci_client.fetch_ci_runs(limit=10, refresh=True)
    assert r1["ok"] is True
    assert r1["cached"] is False
    assert len(r1["runs"]) == 1
    run = r1["runs"][0]
    assert run["id"] == 51654226100
    assert run["sha"] == "2c11099"
    assert run["commit_message"] == "ci: upgrade actions"
    assert run["duration_s"] == 62
    assert [j["name"] for j in run["jobs"]] == ["unit-and-hygiene", "self-e2e"]
    assert run["jobs"][0]["id"] == 159667485100
    assert [s["name"] for s in run["jobs"][0]["steps"]] == ["Checkout repository", "Run unit tests"]
    assert run["jobs"][0]["duration_s"] == 23
    assert len(calls) == 2

    # Second call uses TTL cache without hitting GitHub again
    r2 = ci_client.fetch_ci_runs(limit=10, refresh=False)
    assert r2["cached"] is True
    assert len(calls) == 2

    # refresh=True refetches runs list while reusing immutable completed-jobs cache
    r3 = dash_app.admin_ci_runs(limit=10, refresh=True)
    assert r3["cached"] is False
    assert len(calls) == 3


def test_dispatch_ci_workflow_validation_and_success(monkeypatch):
    ci_client.clear_cache()
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setenv("GITHUB_CI_WORKFLOW", "ci.yml")

    # Invalid refs rejected before token/network access
    for bad in ("../bad", "master; rm -rf /", "has space"):
        with pytest.raises(ValueError):
            ci_client.dispatch_ci_workflow(bad)
        with pytest.raises(HTTPException) as exc:
            dash_app.admin_ci_dispatch({"ref": bad})
        assert exc.value.status_code == 400

    # Missing token rejected cleanly
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "")
    with pytest.raises(PermissionError):
        ci_client.dispatch_ci_workflow("master")
    with pytest.raises(HTTPException) as exc_tok:
        dash_app.admin_ci_dispatch({"ref": "master"})
    assert exc_tok.value.status_code == 400

    # Valid token posts to dispatches and clears cache
    posted = []
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "fake-token")
    ci_client._RUNS_CACHE[("org/demo", "ci.yml", 10)] = (999999999.0, {"ok": True})

    def _fake_post(url, method="GET", token="", payload=None, timeout=8):
        posted.append((url, method, payload))
        return 204, {}

    monkeypatch.setattr(ci_client, "_github_request", _fake_post)
    out = dash_app.admin_ci_dispatch({"ref": "feat/admin-ci-dashboard"})
    assert out == {"ok": True, "repo": "org/demo", "workflow": "ci.yml", "ref": "feat/admin-ci-dashboard"}
    assert posted == [
        (
            "https://api.github.com/repos/org/demo/actions/workflows/ci.yml/dispatches",
            "POST",
            {"ref": "feat/admin-ci-dashboard"},
        )
    ]
    assert ("org/demo", "ci.yml", 10) not in ci_client._RUNS_CACHE


def test_parse_pytest_log_and_fetch_job_logs(monkeypatch):
    ci_client.clear_cache()
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "fake-token")

    sample_log = "\n".join([
        "2026-12-24T19:30:05.000Z ##[group]Run python -m py_compile db.py",
        "2026-12-24T19:30:05.500Z ##[endgroup]",
        "2026-12-24T19:30:06.000Z ##[group]Run FORBIDDEN=$(git ls-files .env)",
        "2026-12-24T19:30:06.500Z ##[endgroup]",
        "2026-12-24T19:30:07.000Z ##[group]Run ruff check --select=E9,F63,F7,F82 .",
        "2026-12-24T19:30:07.500Z All checks passed!",
        "2026-12-24T19:30:07.600Z ##[endgroup]",
        "2026-12-24T19:30:08.000Z ##[group]Run python - <<'PY'",
        "2026-12-24T19:30:08.500Z Secret scan clean",
        "2026-12-24T19:30:08.600Z ##[endgroup]",
        "2026-12-24T19:30:09.000Z ##[group]Run docker build -t mahyrai-core:ci .",
        "2026-12-24T19:30:09.500Z container_import_ok",
        "2026-12-24T19:30:09.600Z ##[endgroup]",
        "2026-12-24T19:30:09.700Z ##[group]Run docker run -d --name mahyrai-stg-smoke",
        "2026-12-24T19:30:09.900Z Staging smoke check passed: HTTP 200 on /login",
        "2026-12-24T19:30:10.000Z ##[endgroup]",
        "2026-12-24T19:30:10.123Z ============================= test session starts ==============================",
        "2026-12-24T19:30:11.000Z unit_tests/test_admin_ci.py::test_a \x1b[32mPASSED\x1b[0m [ 50%]",
        "2026-12-24T19:30:11.500Z self_tests/test_mahyrai_self_e2e.py::test_01 \x1b[31mFAILED\x1b[0m [100%]",
        "2026-12-24T19:30:12.000Z ========================= 1 failed, 1 passed in 1.23s ==========================",
    ])
    calls = []

    def _fake_text(url, token="", timeout=12):
        calls.append(url)
        return 200, sample_log

    monkeypatch.setattr(ci_client, "_github_get_text", _fake_text)

    res1 = ci_client.fetch_job_logs(159667485100)
    assert res1["ok"] is True
    assert res1["cached"] is False
    assert res1["passed"] == 1
    assert res1["failed"] == 1
    assert res1["total"] == 2
    assert "1 failed, 1 passed in 1.23s" in res1["summary"]
    assert "py_compile" in res1["step_snippets"]["syntax"]
    assert "FORBIDDEN=" in res1["step_snippets"]["hygiene"]
    assert "FORBIDDEN=" not in res1["step_snippets"]["syntax"]
    assert "All checks passed!" in res1["step_snippets"]["lint"]
    assert "Secret scan clean" in res1["step_snippets"]["security"]
    assert "container_import_ok" in res1["step_snippets"]["build"]
    assert "HTTP 200 on /login" in res1["step_snippets"]["smoke"]
    assert res1["tests"][0] == {
        "nodeid": "unit_tests/test_admin_ci.py::test_a",
        "file": "unit_tests/test_admin_ci.py",
        "test": "test_a",
        "outcome": "PASSED",
    }
    assert res1["tests"][1]["outcome"] == "FAILED"
    assert "\x1b[" not in res1["log_tail"]
    assert len(calls) == 1

    # Second call uses 5-min cache
    res2 = dash_app.admin_ci_job_logs(159667485100)
    assert res2["cached"] is True
    assert len(calls) == 1


def test_dispatch_staging_deploy(monkeypatch):
    ci_client.clear_cache()
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setenv("GITHUB_STAGING_WORKFLOW", "deploy-staging.yml")
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "fake-token")
    posted = []

    def _fake_req(url, method="GET", token="", payload=None, timeout=8):
        if method == "POST":
            posted.append((url, method, payload))
            return 204, {}
        if "/jobs" in url:
            return 200, {"jobs": []}
        return 200, {
            "workflow_runs": [
                {
                    "id": 1,
                    "name": "CI",
                    "status": "completed",
                    "conclusion": "success",
                    "head_branch": "master",
                    "head_sha": "aaa1111deadbeef",
                    "head_commit": {"message": "feat: new"},
                    "event": "push",
                    "created_at": "2026-12-25T15:00:00Z",
                    "run_started_at": "2026-12-25T15:00:00Z",
                    "updated_at": "2026-12-25T15:01:00Z",
                    "html_url": "https://github.com/org/demo/actions/runs/1",
                }
            ]
        }

    monkeypatch.setattr(ci_client, "_github_request", _fake_req)
    out = dash_app.admin_ci_deploy_staging({"ref": "master"})
    assert out == {"ok": True, "repo": "org/demo", "workflow": "deploy-staging.yml", "ref": "master"}
    assert posted == [
        (
            "https://api.github.com/repos/org/demo/actions/workflows/deploy-staging.yml/dispatches",
            "POST",
            {"ref": "master"},
        )
    ]


def test_fetch_ci_runs_fetches_jobs_for_all_returned_runs(monkeypatch):
    ci_client.clear_cache()
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setenv("GITHUB_CI_WORKFLOW", "ci.yml")
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "fake-token")
    job_calls = []

    def _fake_req(url, **kw):
        if "/jobs" in url:
            rid = int(url.split("/runs/")[1].split("/jobs")[0])
            job_calls.append(rid)
            return 200, {
                "jobs": [
                    {
                        "id": rid * 10,
                        "name": "unit-and-hygiene",
                        "status": "completed",
                        "conclusion": "success",
                        "steps": [],
                    }
                ]
            }
        return 200, {
            "workflow_runs": [
                {
                    "id": 100 + i,
                    "name": "CI",
                    "status": "completed",
                    "conclusion": "success",
                    "head_branch": "master",
                    "head_sha": f"abc000{i}",
                    "head_commit": {"message": f"run {i}"},
                    "event": "push",
                    "created_at": "2026-12-25T10:00:00Z",
                    "run_started_at": "2026-12-25T10:00:00Z",
                    "updated_at": "2026-12-25T10:01:00Z",
                    "html_url": f"https://github.com/org/demo/actions/runs/{100 + i}",
                }
                for i in range(7)
            ]
        }

    monkeypatch.setattr(ci_client, "_github_request", _fake_req)

    r1 = ci_client.fetch_ci_runs(limit=10, refresh=True)
    assert len(r1["runs"]) == 7
    assert all(len(run["jobs"]) == 1 for run in r1["runs"])
    assert len(job_calls) == 7

    # Subsequent refresh=True reuses _COMPLETED_JOBS_CACHE without refetching /jobs
    r2 = ci_client.fetch_ci_runs(limit=10, refresh=True)
    assert all(len(run["jobs"]) == 1 for run in r2["runs"])
    assert len(job_calls) == 7


def test_dispatch_production_deploy(monkeypatch):
    ci_client.clear_cache()
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setenv("GITHUB_PRODUCTION_WORKFLOW", "deploy-production.yml")
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "fake-token")
    posted = []

    def _fake_req(url, method="GET", token="", payload=None, timeout=8):
        if method == "POST":
            posted.append((url, method, payload))
            return 204, {}
        if "/jobs" in url:
            return 200, {"jobs": []}
        return 200, {
            "workflow_runs": [
                {
                    "id": 2,
                    "name": "Deploy Staging",
                    "status": "completed",
                    "conclusion": "success",
                    "head_branch": "master",
                    "head_sha": "aaa1111deadbeef",
                    "head_commit": {"message": "staged"},
                    "event": "workflow_dispatch",
                    "created_at": "2026-12-25T15:02:00Z",
                    "run_started_at": "2026-12-25T15:02:00Z",
                    "updated_at": "2026-12-25T15:03:00Z",
                    "html_url": "https://github.com/org/demo/actions/runs/2",
                }
            ]
        }

    monkeypatch.setattr(ci_client, "_github_request", _fake_req)
    out = dash_app.admin_ci_deploy_production({"ref": "master"})
    assert out == {"ok": True, "repo": "org/demo", "workflow": "deploy-production.yml", "ref": "master"}
    assert posted == [
        (
            "https://api.github.com/repos/org/demo/actions/workflows/deploy-production.yml/dispatches",
            "POST",
            {"ref": "master"},
        )
    ]

    sample_prod_log = "\n".join([
        "2026-12-25T15:00:01Z [prod:backup]",
        "2026-12-25T15:00:02Z Backup saved: data/backups/testcases.db",
        "2026-12-25T15:00:03Z ##[group]Next step",
        "2026-12-25T15:00:04Z [prod:pull]",
        "2026-12-25T15:00:05Z Pulled master at abc1234",
        "2026-12-25T15:00:06Z ##[group]Next step",
        "2026-12-25T15:00:07Z [prod:restart]",
        "2026-12-25T15:00:08Z Restarted mahyrai-core.service",
        "2026-12-25T15:00:09Z ##[group]Next step",
        "2026-12-25T15:00:10Z [prod:smoke]",
        "2026-12-25T15:00:11Z Production smoke check passed: HTTP 200 on /login",
    ])
    parsed = ci_client.parse_pytest_log(sample_prod_log)
    assert "Backup saved" in parsed["step_snippets"]["backup"]
    assert "Pulled master" in parsed["step_snippets"]["pull"]
    assert "Restarted mahyrai-core.service" in parsed["step_snippets"]["restart"]
    assert "HTTP 200 on /login" in parsed["step_snippets"]["prod_smoke"]


def test_promotion_gate_transitions_and_guards(monkeypatch):
    def _mk_run(name, sha, status="completed", conclusion="success", branch="master"):
        return {
            "name": name,
            "sha": sha,
            "status": status,
            "conclusion": conclusion,
            "branch": branch,
        }

    # 1. New commit (CI passed, not yet staged) -> Staging ON, Prod OFF
    p1 = ci_client.compute_promotion_state([_mk_run("CI", "aaa1111")])
    assert p1["can_deploy_staging"] is True
    assert p1["can_deploy_production"] is False
    assert "aaa1111" in p1["production_reason"]

    # 2. Deploy Staging passed -> Staging OFF, Prod ON
    staged = [_mk_run("Deploy Staging", "aaa1111"), _mk_run("CI", "aaa1111")]
    p2 = ci_client.compute_promotion_state(staged)
    assert p2["can_deploy_staging"] is False
    assert p2["can_deploy_production"] is True

    # 3. Deploy Production passed -> both OFF
    prod_done = [_mk_run("Deploy Production", "aaa1111")] + staged
    p3 = ci_client.compute_promotion_state(prod_done)
    assert p3["can_deploy_staging"] is False
    assert p3["can_deploy_production"] is False

    # 4. Deploy currently running -> both OFF
    running = [_mk_run("Deploy Staging", "aaa1111", status="in_progress", conclusion="")]
    p4 = ci_client.compute_promotion_state(running)
    assert p4["can_deploy_staging"] is False
    assert p4["can_deploy_production"] is False

    # 5. Deploy Staging failed -> retry allowed, Prod still OFF
    failed_stg = [_mk_run("Deploy Staging", "aaa1111", status="completed", conclusion="failure")]
    p5 = ci_client.compute_promotion_state(failed_stg)
    assert p5["can_deploy_staging"] is True
    assert p5["can_deploy_production"] is False

    # 6. Newer commit lands on master -> resets to Staging ON, Prod OFF
    p6 = ci_client.compute_promotion_state([_mk_run("CI", "bbb2222")] + prod_done)
    assert p6["target_sha"] == "bbb2222"
    assert p6["can_deploy_staging"] is True
    assert p6["can_deploy_production"] is False

    # Backend HTTP 409 guards
    monkeypatch.setenv("GITHUB_REPO", "org/demo")
    monkeypatch.setattr(ci_client, "resolve_token", lambda: "fake-token")

    monkeypatch.setattr(ci_client, "fetch_ci_runs", lambda limit=15, refresh=True: {"ok": True, "runs": [_mk_run("CI", "aaa1111")]})
    with pytest.raises(HTTPException) as exc1:
        dash_app.admin_ci_deploy_production({"ref": "master"})
    assert exc1.value.status_code == 409

    monkeypatch.setattr(ci_client, "fetch_ci_runs", lambda limit=15, refresh=True: {"ok": True, "runs": staged})
    with pytest.raises(HTTPException) as exc2:
        dash_app.admin_ci_deploy_staging({"ref": "master"})
    assert exc2.value.status_code == 409

    monkeypatch.setattr(ci_client, "fetch_ci_runs", lambda limit=15, refresh=True: {"ok": True, "runs": prod_done})
    with pytest.raises(HTTPException) as exc3:
        dash_app.admin_ci_deploy_staging({"ref": "master"})
    assert exc3.value.status_code == 409
    with pytest.raises(HTTPException) as exc4:
        dash_app.admin_ci_deploy_production({"ref": "master"})
    assert exc4.value.status_code == 409


def test_parse_pytest_log_prod_connect_snippets():
    ssh_fail_log = "\n".join([
        "2026-12-25T17:44:07Z ##[group]Run MISSING=\"\"",
        "2026-12-25T17:44:07Z All required production secrets are configured.",
        "2026-12-25T17:45:31Z ##[group]Run mkdir -p ~/.ssh",
        "2026-12-25T17:45:31Z ssh-keyscan -H \"$PROD_SSH_HOST\" >> ~/.ssh/known_hosts",
        "2026-12-25T17:45:36Z ##[error]Process completed with exit code 1.",
    ])
    parsed_ssh = ci_client.parse_pytest_log(ssh_fail_log)
    assert "ssh-keyscan" in parsed_ssh["step_snippets"]["connect"]
    assert "exit code 1" in parsed_ssh["step_snippets"]["connect"]

    secrets_fail_log = "\n".join([
        "2026-12-25T17:44:07Z ##[group]Run MISSING=\"\"",
        "2026-12-25T17:44:07Z ERROR: Missing required GitHub Secrets for production deploy: PROD_SSH_HOST",
        "2026-12-25T17:44:07Z ##[error]Process completed with exit code 1.",
    ])
    parsed_sec = ci_client.parse_pytest_log(secrets_fail_log)
    assert "Missing required GitHub Secrets" in parsed_sec["step_snippets"]["connect"]
