"""Database test case (SQLite). Schema sesuai docs/drafts/DRAFT-TESTCASE-DB.md.

Multi-tenant (Fase 0, docs/drafts/DRAFT-PRODUCT.md): semua tabel tenant-owned punya
`workspace_id`. SATU-SATUNYA sumber workspace aktif adalah `resolve_workspace()`
— saat ini env WORKSPACE_ID dengan fallback 'default' (belum ada login);
saat auth masuk (Fase 3) hanya resolver ini yang berubah (baca sesi), bukan
puluhan query. Aturan: TIDAK BOLEH ada query tenant-owned tanpa filter
workspace_id.
"""
import contextvars
import json
import os
import sqlite3
import time
from pathlib import Path

_ACTIVE_WORKSPACE: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_active_workspace", default=None
)


def set_request_workspace(ws_id: str | None):
    return _ACTIVE_WORKSPACE.set(ws_id)


def reset_request_workspace(token) -> None:
    _ACTIVE_WORKSPACE.reset(token)

ROOT = Path(__file__).resolve().parent          # mahyrAI/
DB_PATH = ROOT / "data" / "testcases.db"
SEED_DIR = ROOT / "data" / "seed"

# Tabel yang data-nya milik satu workspace (tenant). Filter WAJIB di tiap query.
TENANT_TABLES = ("test_cases", "test_data", "test_steps",
                 "test_vars", "test_case_runs")

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    access_key TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS test_cases (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    code      TEXT UNIQUE NOT NULL,
    title     TEXT,
    module    TEXT,
    description TEXT,
    priority  TEXT DEFAULT 'normal',
    tags      TEXT DEFAULT '[]',
    status    TEXT DEFAULT 'draft',
    created_at TEXT,
    updated_at TEXT,
    workspace_id TEXT NOT NULL DEFAULT 'default'
);

CREATE TABLE IF NOT EXISTS test_data (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tc_id     INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    key       TEXT NOT NULL,
    value     TEXT,
    env       TEXT DEFAULT 'dev',
    workspace_id TEXT NOT NULL DEFAULT 'default'
);

CREATE TABLE IF NOT EXISTS test_case_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT,
    tc_code     TEXT,
    status      TEXT,
    duration_s  REAL,
    started_at  TEXT,
    workspace_id TEXT NOT NULL DEFAULT 'default'
);

CREATE TABLE IF NOT EXISTS test_steps (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tc_id     INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    seq       INTEGER NOT NULL,
    action    TEXT,
    test_data TEXT,
    expected  TEXT,
    workspace_id TEXT NOT NULL DEFAULT 'default'
);

CREATE TABLE IF NOT EXISTS test_vars (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tc_id     INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    key       TEXT NOT NULL,
    value     TEXT,
    workspace_id TEXT NOT NULL DEFAULT 'default'
);

CREATE TABLE IF NOT EXISTS subscriptions (
    workspace_id TEXT PRIMARY KEY,
    tier         TEXT NOT NULL DEFAULT 'free',
    tokens_used  INTEGER NOT NULL DEFAULT 0,
    tokens_limit INTEGER NOT NULL DEFAULT 100000,
    updated_at   TEXT
);

CREATE TABLE IF NOT EXISTS cms_models (
    id            TEXT PRIMARY KEY,
    label         TEXT NOT NULL,
    description   TEXT DEFAULT '',
    required_tier TEXT NOT NULL DEFAULT 'free',
    enabled       INTEGER NOT NULL DEFAULT 1,
    sort_order    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cms_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user',
    workspace_id  TEXT NOT NULL DEFAULT 'default',
    created_at    TEXT
);

CREATE TABLE IF NOT EXISTS user_sessions (
    token        TEXT PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL,
    role         TEXT NOT NULL,
    expires_at   REAL NOT NULL
);
"""


def resolve_workspace():
    """Workspace aktif untuk request/proses ini — CHOKE POINT tenancy.

    Reads request-scoped ContextVar first (set by auth middleware),
    then env WORKSPACE_ID, falling back to 'default'.
    """
    ws = _ACTIVE_WORKSPACE.get()
    if ws:
        return ws
    return os.environ.get("WORKSPACE_ID", "default")


def _migrate(db):
    """Migrasi idempotent ke skema multi-tenant untuk DB lama (pre-Fase 0):
    tambah kolom workspace_id (DEFAULT 'default' → data lama jadi milik
    workspace default) dan pastikan baris workspace default ada."""
    for table in TENANT_TABLES:
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if "workspace_id" not in cols:
            db.execute(f"ALTER TABLE {table} "
                       f"ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default'")
    ws_cols = {r[1] for r in db.execute("PRAGMA table_info(workspaces)")}
    if "access_key" not in ws_cols:
        db.execute("ALTER TABLE workspaces ADD COLUMN access_key TEXT")
    db.execute(
        "INSERT OR IGNORE INTO workspaces (id, name, created_at) "
        "VALUES ('default', 'Default', ?)",
        (time.strftime("%Y-%m-%dT%H:%M:%S"),))
    db.commit()


def init_db():
    db = sqlite3.connect(str(DB_PATH))
    db.executescript(SCHEMA)
    _migrate(db)
    db.commit()
    return db


def seed_from_json(db, filepath=None):
    """Import TC dari JSON seed file. Format array of objects sesuai schema.

    Semua baris diberi workspace aktif (resolve_workspace()) — seeding di
    workspace lain tidak menimpa data workspace lainnya.
    """
    path = Path(filepath) if filepath else SEED_DIR / "scenarios.json"
    if not path.exists():
        return 0
    ws = resolve_workspace()
    data = json.loads(path.read_text())
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    count = 0
    for item in data:
        tc = item.get("tc", {})
        code = tc.get("code")
        if not code:
            continue
        db.execute(
            """INSERT OR REPLACE INTO test_cases
               (code, title, module, description, priority, tags, status,
                created_at, updated_at, workspace_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                code,
                tc.get("title", ""),
                tc.get("module", ""),
                tc.get("description", ""),
                tc.get("priority", "normal"),
                json.dumps(tc.get("tags", []), ensure_ascii=False),
                tc.get("status", "draft"),
                now, now, ws,
            ),
        )
        tc_id = db.execute(
            "SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?",
            (code, ws)).fetchone()[0]

        # test_data (preconditions, expected results, test msisdn, etc.)
        for d in item.get("data", []):
            db.execute(
                "INSERT INTO test_data (tc_id, key, value, env, workspace_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (tc_id, d.get("key"), json.dumps(d.get("value"), ensure_ascii=False),
                 d.get("env", "dev"), ws),
            )
        count += 1
    db.commit()
    return count


def seed_steps_from_json(db, filepath=None):
    """Import step + test data dari data/seed/steps.json (key = code scenario).

    Format: { "<CODE>": { "precondition": str, "test_data": {k: v},
                          "steps": [{action, test_data, expected}] } }
    Idempoten: baris lama untuk TC itu dihapus dulu (di workspace aktif).
    """
    path = Path(filepath) if filepath else SEED_DIR / "steps.json"
    if not path.exists():
        return 0
    ws = resolve_workspace()
    data = json.loads(path.read_text())
    count = 0
    for code, item in data.items():
        if code.startswith("_") or not isinstance(item, dict):
            continue
        row = db.execute(
            "SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?",
            (code, ws)).fetchone()
        if not row:
            continue
        tc_id = row[0]
        db.execute("DELETE FROM test_steps WHERE tc_id = ?", (tc_id,))
        for seq, st in enumerate(item.get("steps", []), 1):
            db.execute(
                "INSERT INTO test_steps (tc_id, seq, action, test_data, expected, "
                "workspace_id) VALUES (?, ?, ?, ?, ?, ?)",
                (tc_id, seq, st.get("action", ""), st.get("test_data", ""),
                 st.get("expected", ""), ws),
            )
        db.execute("DELETE FROM test_vars WHERE tc_id = ?", (tc_id,))
        for k, v in (item.get("test_data") or {}).items():
            val = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            db.execute(
                "INSERT INTO test_vars (tc_id, key, value, workspace_id) "
                "VALUES (?, ?, ?, ?)", (tc_id, k, val, ws))
        # precondition disimpan sebagai var reserved (diawali "_") — dipakai
        # dashboard untuk ringkasan, tidak diedit sebagai test data.
        pre = item.get("precondition")
        if pre:
            db.execute(
                "INSERT INTO test_vars (tc_id, key, value, workspace_id) "
                "VALUES (?, ?, ?, ?)", (tc_id, "_precondition", pre, ws))
        count += 1
    db.commit()
    return count


def get_connection():
    db = sqlite3.connect(str(DB_PATH))
    # idempotent — pastikan tabel baru ada + migrasi multi-tenant per kolom
    db.executescript(SCHEMA)
    _migrate(db)
    return db


def vars_for_run(code=None, tests=None):
    """Test data (vars) untuk satu run, tanpa key reserved ('_').

    Pakai `code` bila ada; kalau tidak, cocokkan `tests` (pytest_path) ke TC.
    Hanya mencari di workspace aktif. Dipakai dashboard untuk menyuntikkan
    TC_VARS ke proses pytest.
    """
    ws = resolve_workspace()
    db = get_connection()
    try:
        if not code and tests:
            wanted = set(tests)
            for tc_code, raw in db.execute(
                    "SELECT tc.code, d.value FROM test_data d "
                    "JOIN test_cases tc ON tc.id = d.tc_id "
                    "WHERE d.key = 'pytest_path' AND tc.workspace_id = ?",
                    (ws,)):
                try:
                    path = json.loads(raw)
                except Exception:
                    path = str(raw).strip('"')
                if path in wanted:
                    code = tc_code
                    break
        if not code:
            return {}
        rows = db.execute(
            "SELECT key, value FROM test_vars WHERE tc_id = "
            "(SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?)",
            (code, ws)).fetchall()
    finally:
        db.close()
    return {k: ("" if v is None else str(v))
            for k, v in rows if not str(k).startswith("_")}
