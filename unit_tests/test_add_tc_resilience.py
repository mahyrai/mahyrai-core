"""Layer 1 resilience tests for + Add TC (media upload, command/attachments isolation, batch generate)."""
import asyncio
import io

import pytest
from fastapi import HTTPException, UploadFile

import db
from dashboard import ai_harness, app as app_mod, cms, subscription


def _setup_env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(app_mod, "ROOT", tmp_path)
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(app_mod, "MEDIA", media_dir)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(app_mod, "RUNS", runs_dir)
    db.init_db()
    return media_dir


def test_upload_ai_media_accepts_video_images_and_prd_docs(tmp_path, monkeypatch):
    media_dir = _setup_env(tmp_path, monkeypatch)
    subscription.set_workspace_tier("ws-pro", "pro")

    tok = db.set_request_workspace("ws-pro")
    try:
        for fname in (
            "screen.png",
            "flow.mp4",
            "demo.mov",
            "prd.pdf",
            "brd.docx",
            "matrix.xlsx",
            "notes.md",
        ):
            payload = f"payload-for-{fname}".encode("utf-8")
            upload = UploadFile(file=io.BytesIO(payload), filename=fname)
            res = asyncio.run(app_mod.upload_ai_media(file=upload))
            assert "stored" in res and "name" in res
            assert res["name"] == fname
            stored_path = media_dir / res["stored"]
            assert stored_path.is_file()
            assert stored_path.read_bytes() == payload
    finally:
        db.reset_request_workspace(tok)


def test_upload_ai_media_rejects_bad_ext_oversize_and_tier_block(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    subscription.set_workspace_tier("ws-pro", "pro")

    tok = db.set_request_workspace("ws-pro")
    try:
        # Unsupported extensions must be rejected with HTTP 400.
        for bad_name in ("script.sh", "binary.exe", "archive.zip"):
            upload = UploadFile(file=io.BytesIO(b"data"), filename=bad_name)
            with pytest.raises(HTTPException) as exc_ext:
                asyncio.run(app_mod.upload_ai_media(file=upload))
            assert exc_ext.value.status_code == 400

        # Oversize file must be rejected with HTTP 400 mentioning "File terlalu besar".
        monkeypatch.setattr(ai_harness, "MEDIA_MAX", 64)
        big_upload = UploadFile(file=io.BytesIO(b"x" * 128), filename="big.mp4")
        with pytest.raises(HTTPException) as exc_size:
            asyncio.run(app_mod.upload_ai_media(file=big_upload))
        assert exc_size.value.status_code == 400
        assert "File terlalu besar" in str(exc_size.value.detail)

        # Tier entitlement block must return HTTP 403.
        monkeypatch.setattr(
            cms,
            "check_workspace_entitlement",
            lambda ws, feat: (False, "Media upload tidak tersedia di tier Free"),
        )
        blocked_upload = UploadFile(file=io.BytesIO(b"ok"), filename="shot.png")
        with pytest.raises(HTTPException) as exc_tier:
            asyncio.run(app_mod.upload_ai_media(file=blocked_upload))
        assert exc_tier.value.status_code == 403
    finally:
        db.reset_request_workspace(tok)


def test_add_tc_command_and_attachments_isolated_and_sanitized(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)

    tok_a = db.set_request_workspace("ws-a")
    try:
        res = app_mod.create_scenario({
            "code": "WSA-CMD-01",
            "title": "Login dan cek badge",
            "module": "Web Alpha",
            "description": "Login lalu cek badge=2",
            "pytest_path": "tests/ws-a/test_alpha.py::test_wsa_cmd_01",
            "attachments": [
                {"stored": "1234_prd.pdf", "name": "prd.pdf"},
                {"stored": "../../etc/passwd", "name": "traversal.txt"},
            ],
            "status": "active",
        })
        assert res["ok"] is True
        assert res["workspace_id"] == "ws-a"

        scns_a = app_mod.list_scenarios()["scenarios"]
        assert len(scns_a) == 1
        created = scns_a[0]
        assert created["description"] == "Login lalu cek badge=2"
        assert created["attachments"] == [
            {"stored": "1234_prd.pdf", "name": "prd.pdf"},
            {"stored": "passwd", "name": "traversal.txt"},
        ]
        assert created["script_exists"] is False
    finally:
        db.reset_request_workspace(tok_a)

    tok_b = db.set_request_workspace("ws-b")
    try:
        assert app_mod.list_scenarios()["scenarios"] == []
    finally:
        db.reset_request_workspace(tok_b)


def test_batch_generate_per_function_detection(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)

    tok_a = db.set_request_workspace("ws-a")
    try:
        app_mod.create_scenario({
            "code": "SD-INV-07",
            "title": "Inventory case 7",
            "module": "Web SauceDemo",
            "pytest_path": "tests/ws-a/test_inv.py::test_sd_inv_07",
            "status": "active",
        })
        app_mod.create_scenario({
            "code": "SD-INV-08",
            "title": "Inventory case 8",
            "module": "Web SauceDemo",
            "pytest_path": "tests/ws-a/test_inv.py::test_sd_inv_08",
            "status": "active",
        })

        before = {s["code"]: s["script_exists"] for s in app_mod.list_scenarios()["scenarios"]}
        assert before == {"SD-INV-07": False, "SD-INV-08": False}

        script_file = tmp_path / "tests" / "ws-a" / "test_inv.py"
        script_file.parent.mkdir(parents=True, exist_ok=True)
        script_file.write_text("def test_sd_inv_07():\n    pass\n", encoding="utf-8")

        partial = {s["code"]: s["script_exists"] for s in app_mod.list_scenarios()["scenarios"]}
        assert partial == {"SD-INV-07": True, "SD-INV-08": False}

        script_file.write_text(
            "def test_sd_inv_07():\n    pass\n\ndef test_sd_inv_08():\n    pass\n",
            encoding="utf-8",
        )
        full = {s["code"]: s["script_exists"] for s in app_mod.list_scenarios()["scenarios"]}
        assert full == {"SD-INV-07": True, "SD-INV-08": True}
    finally:
        db.reset_request_workspace(tok_a)
