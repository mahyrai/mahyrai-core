"""Tulis meta.json untuk run CLI — dipanggil run_tc.sh setelah pytest selesai.

Ditulis SEKALI di akhir (tidak pernah berstatus "running") supaya run yang
dibunuh paksa tidak meninggalkan status basi yang memblokir run dashboard
(guard 409 di app.py::start_run). Status dibaca dari result.xml; exit code
pytest dipakai sebagai fallback/koreksi.

Env (diset run_tc.sh): MAHYRAI_RUN_DIR, MAHYRAI_RC, MAHYRAI_STARTED,
MAHYRAI_DURATION, MAHYRAI_TEST, MAHYRAI_CAPS.
"""
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path

import secrets_crypto

ROOT_DIR = Path(__file__).resolve().parent
rdir = Path(os.environ["MAHYRAI_RUN_DIR"])
xml_path = rdir / "result.xml"
secrets_crypto.sanitize_file(rdir / "output.log", ROOT_DIR)
secrets_crypto.sanitize_file(xml_path, ROOT_DIR)

res = {}
if xml_path.exists():
    root = ET.parse(xml_path).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    if suite is not None:
        total = int(suite.get("tests", 0))
        failed = int(suite.get("failures", 0))
        errors = int(suite.get("errors", 0))
        skipped = int(suite.get("skipped", 0))
        res = {"total": total, "failed": failed, "errors": errors,
               "skipped": skipped, "passed": total - failed - errors - skipped}

rc = int(os.environ.get("MAHYRAI_RC", "1"))
if not res:
    status = "error"
elif res["failed"] or res["errors"]:
    status = "failed"
else:
    status = "passed"
# exit code pytest selain 0 (pass) / 1 (test gagal) = masalah koleksi/runner
if rc not in (0, 1) and status == "passed":
    status = "error"

meta = {
    "id": rdir.name,
    "caps": os.environ.get("MAHYRAI_CAPS", ""),
    "tests": [os.environ.get("MAHYRAI_TEST", "")],
    "code": None,
    "vars": None,
    "workspace_id": os.environ.get("WORKSPACE_ID", "default"),
    "started": float(os.environ.get("MAHYRAI_STARTED", "0")),
    "duration": float(os.environ.get("MAHYRAI_DURATION", "0")),
    "status": status,
    "source": "cli",
    **res,
}
(rdir / "meta.json").write_text(json.dumps(meta, indent=2))
print(f"[cli] run tercatat → {rdir.name} ({status})", flush=True)
