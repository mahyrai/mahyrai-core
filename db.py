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
import re
import sqlite3
import time
from pathlib import Path

import secrets_crypto

_ACTIVE_WORKSPACE: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_active_workspace", default=None
)


def set_request_workspace(ws_id: str | None):
    return _ACTIVE_WORKSPACE.set(ws_id)


def reset_request_workspace(token) -> None:
    _ACTIVE_WORKSPACE.reset(token)


_NAMING_ACRONYMS = {"rscm", "api", "db", "sql", "ui", "qa", "id", "url", "otp", "sso", "sdk"}


def normalize_module_name(module: str) -> str:
    """Normalize module name to '<Platform> <App Name>' Title Case per docs/NAMING_CONVENTION.md."""
    raw = (module or "").strip()
    if not raw:
        return "General"
    if " " in raw and "_" not in raw:
        return raw
    parts = [p for p in raw.split("_") if p]
    if not parts:
        return "General"
    prefix = ""
    last = parts[-1].lower()
    if last in ("web", "api", "mobile", "db", "sql") and len(parts) > 1:
        parts.pop()
        prefix = last.upper() if last in ("api", "db", "sql") else last.capitalize()
    body_parts = []
    for p in parts:
        low = p.lower()
        body_parts.append(low.upper() if low in _NAMING_ACRONYMS else p.capitalize())
    body = " ".join(body_parts)
    return f"{prefix} {body}".strip() if prefix else body

ROOT = Path(__file__).resolve().parent          # mahyrAI/
from config.environments import get_db_path  # noqa: E402

DB_PATH = get_db_path()
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
SEED_DIR = ROOT / "data" / "seed"

# Tabel yang data-nya milik satu workspace (tenant). Filter WAJIB di tiap query.
TENANT_TABLES = ("test_cases", "test_data", "test_steps",
                 "test_vars", "test_case_runs", "qa_notes", "workspace_vars")

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    access_key TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS test_cases (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    code      TEXT NOT NULL,
    title     TEXT,
    module    TEXT,
    description TEXT,
    priority  TEXT DEFAULT 'normal',
    tags      TEXT DEFAULT '[]',
    status    TEXT DEFAULT 'draft',
    created_at TEXT,
    updated_at TEXT,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    UNIQUE(workspace_id, code)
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
    tokens_limit INTEGER NOT NULL DEFAULT 250000,
    updated_at   TEXT
);

CREATE TABLE IF NOT EXISTS cms_models (
    id                TEXT PRIMARY KEY,
    label             TEXT NOT NULL,
    description       TEXT DEFAULT '',
    required_tier     TEXT NOT NULL DEFAULT 'free',
    enabled           INTEGER NOT NULL DEFAULT 1,
    sort_order        INTEGER NOT NULL DEFAULT 0,
    provider_model_id TEXT DEFAULT ''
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

CREATE TABLE IF NOT EXISTS workspace_smtp (
    workspace_id TEXT PRIMARY KEY,
    host         TEXT NOT NULL,
    port         INTEGER NOT NULL DEFAULT 465,
    username     TEXT NOT NULL,
    password     TEXT NOT NULL,
    updated_at   TEXT
);

CREATE TABLE IF NOT EXISTS workspace_vars (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    key          TEXT NOT NULL,
    value        TEXT NOT NULL DEFAULT '',
    is_secret    INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT,
    UNIQUE(workspace_id, key)
);

CREATE TABLE IF NOT EXISTS qa_notes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    module       TEXT DEFAULT '',
    tc_code      TEXT DEFAULT '',
    category     TEXT NOT NULL DEFAULT 'note',
    summary      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open',
    created_at   TEXT,
    updated_at   TEXT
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
    cm_cols = {r[1] for r in db.execute("PRAGMA table_info(cms_models)")}
    if cm_cols and "provider_model_id" not in cm_cols:
        db.execute("ALTER TABLE cms_models ADD COLUMN provider_model_id TEXT DEFAULT ''")
    tc_ddl = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='test_cases'").fetchone()
    if tc_ddl and "UNIQUE(workspace_id, code)" not in (tc_ddl[0] or ""):
        db.execute("PRAGMA foreign_keys=OFF")
        db.executescript("""
            CREATE TABLE test_cases_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                title TEXT,
                module TEXT,
                description TEXT,
                priority TEXT DEFAULT 'normal',
                tags TEXT DEFAULT '[]',
                status TEXT DEFAULT 'draft',
                created_at TEXT,
                updated_at TEXT,
                workspace_id TEXT NOT NULL DEFAULT 'default',
                UNIQUE(workspace_id, code)
            );
            INSERT INTO test_cases_new (id, code, title, module, description, priority, tags, status, created_at, updated_at, workspace_id)
            SELECT id, code, title, module, description, priority, tags, status, created_at, updated_at, workspace_id FROM test_cases;
            DROP TABLE test_cases;
            ALTER TABLE test_cases_new RENAME TO test_cases;
        """)
        db.execute("PRAGMA foreign_keys=ON")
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
                "VALUES (?, ?, ?, ?)", (tc_id, k, secrets_crypto.encrypt_var(k, val), ws))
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

    Workspace-level `workspace_vars` disuntikkan sebagai base, lalu di-override
    oleh `test_vars` milik TC (bila ada). Hanya mencari di workspace aktif.
    """
    ws = resolve_workspace()
    merged = {v["key"]: v["value"] for v in list_workspace_vars(ws, decrypt=True)}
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
        if code:
            rows = db.execute(
                "SELECT key, value FROM test_vars WHERE tc_id = "
                "(SELECT id FROM test_cases WHERE code = ? AND workspace_id = ?)",
                (code, ws)).fetchall()
            for k, v in rows:
                if not str(k).startswith("_"):
                    merged[k] = secrets_crypto.decrypt_var(v)
    finally:
        db.close()
    return merged


def get_workspace_smtp(workspace_id=None):
    """Return saved custom SMTP configuration for a workspace, or None."""
    ws = workspace_id or resolve_workspace()
    with get_connection() as con:
        row = con.execute(
            "SELECT workspace_id, host, port, username, password, updated_at "
            "FROM workspace_smtp WHERE workspace_id=?",
            (ws,),
        ).fetchone()
    if not row:
        return None
    return {
        "workspace_id": row[0],
        "host": row[1],
        "port": int(row[2]),
        "username": row[3],
        "password": row[4],
        "updated_at": row[5],
    }


def set_workspace_smtp(host, port, username, password=None, workspace_id=None):
    """Save or update custom SMTP configuration for a workspace."""
    ws = workspace_id or resolve_workspace()
    clean_pass = (password or "").replace(" ", "")
    with get_connection() as con:
        if not clean_pass:
            existing = con.execute(
                "SELECT password FROM workspace_smtp WHERE workspace_id=?",
                (ws,),
            ).fetchone()
            if existing:
                clean_pass = existing[0]
        con.execute(
            """
            INSERT INTO workspace_smtp (workspace_id, host, port, username, password, updated_at)
            VALUES (?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(workspace_id) DO UPDATE SET
                host=excluded.host,
                port=excluded.port,
                username=excluded.username,
                password=excluded.password,
                updated_at=excluded.updated_at
            """,
            (ws, host.strip(), int(port), username.strip(), clean_pass),
        )
        con.commit()
    return get_workspace_smtp(ws)


# ---------------------------------------------------------------------------
# Draft → approve → run workflow untuk TC buatan AI / tester.
# AI TIDAK boleh menulis SQL sendiri (sebelumnya salah `get_conn`/`testcases`
# sehingga TC tidak pernah terdaftar). Pakai dua helper ini.
# ---------------------------------------------------------------------------
def _normalize_priority(raw_priority):
    p = str(raw_priority or "normal").strip().lower()
    return p if p in ("critical", "high", "normal", "low") else "normal"


def _normalize_tags(raw_tags):
    if raw_tags is None:
        return None
    if isinstance(raw_tags, str):
        items = raw_tags.split(",")
    elif isinstance(raw_tags, (list, tuple, set)):
        items = raw_tags
    else:
        raise ValueError("tags harus berupa list atau string dipisah koma")
    out = []
    seen = set()
    for it in items:
        t = str(it or "").strip().lower()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def register_test_case(code, title, module, steps=None, vars=None, pytest_path=None,
                       status="draft", description="", priority="normal",
                       tags=None, workspace_id=None):
    """Daftarkan/perbarui 1 TC (idempotent per workspace+code) dengan workspace_id benar.

    status='draft'  → tampil di dashboard sebagai draft untuk direview tester
                      (belum boleh dijalankan lewat run_tc.sh di workspace non-default).
    status='active' → siap dijalankan.
    steps : list[{"action","test_data","expected"}]; vars : dict (key tanpa '_' = editable).
    Bagian yang None tidak diubah. Return {"code","workspace_id","status","id"}.
    """
    if status not in ("draft", "active"):
        raise ValueError("status harus 'draft' atau 'active'")
    code = (code or "").strip()
    if not code or not (title or "").strip():
        raise ValueError("code dan title wajib diisi")
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    mod = normalize_module_name(module)
    prio = _normalize_priority(priority)
    clean_tags = _normalize_tags(tags)
    if pytest_path is not None:
        pp = str(pytest_path).strip()
        if pp and "-SUITE-" not in code.upper():
            parts = pp.split("::")
            if len(parts) < 2 or not re.match(r"^test_[A-Za-z0-9_]+$", parts[-1].strip()):
                raise ValueError(
                    f"pytest_path '{pp}' wajib menyertakan '::test_<func>' untuk single TC "
                    f"(contoh: '{parts[0]}::test_login_valid')"
                )
        pytest_path = pp
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    con = get_connection()
    try:
        row = con.execute("SELECT id FROM test_cases WHERE workspace_id = ? AND code = ?",
                          (ws, code)).fetchone()
        if row:
            tc_id = row[0]
            if clean_tags is not None:
                con.execute(
                    "UPDATE test_cases SET title=?, module=?, description=?, priority=?, tags=?, "
                    "status=?, updated_at=? WHERE id=?",
                    (title, mod, description, prio, json.dumps(clean_tags), status, now, tc_id))
            else:
                con.execute(
                    "UPDATE test_cases SET title=?, module=?, description=?, priority=?, status=?, "
                    "updated_at=? WHERE id=?",
                    (title, mod, description, prio, status, now, tc_id))
        else:
            cur = con.execute(
                "INSERT INTO test_cases (code, title, module, description, priority, tags, status, "
                "created_at, updated_at, workspace_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (code, title, mod, description, prio, json.dumps(clean_tags or []), status, now, now, ws))
            tc_id = cur.lastrowid
        if steps is not None:
            con.execute("DELETE FROM test_steps WHERE tc_id = ?", (tc_id,))
            for seq, st in enumerate(steps, 1):
                con.execute(
                    "INSERT INTO test_steps (tc_id, seq, action, test_data, expected, workspace_id) "
                    "VALUES (?,?,?,?,?,?)",
                    (tc_id, seq, st.get("action", ""), st.get("test_data", ""),
                     st.get("expected", ""), ws))
        if vars is not None:
            con.execute("DELETE FROM test_vars WHERE tc_id = ?", (tc_id,))
            for k, v in vars.items():
                con.execute(
                    "INSERT INTO test_vars (tc_id, key, value, workspace_id) VALUES (?,?,?,?)",
                    (tc_id, str(k), secrets_crypto.encrypt_var(str(k), v), ws))
        if pytest_path is not None:
            con.execute("DELETE FROM test_data WHERE tc_id = ? AND key = 'pytest_path'", (tc_id,))
            con.execute(
                "INSERT INTO test_data (tc_id, key, value, workspace_id) VALUES (?,?,?,?)",
                (tc_id, "pytest_path", json.dumps(pytest_path), ws))
        con.commit()
    finally:
        con.close()
    return {"id": tc_id, "code": code, "workspace_id": ws, "status": status}


def approve_test_case(code, workspace_id=None):
    """Ubah draft → active SETELAH tester menyetujui draft (rencana + steps)."""
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    con = get_connection()
    try:
        cur = con.execute(
            "UPDATE test_cases SET status='active', updated_at=? WHERE workspace_id=? AND code=?",
            (time.strftime("%Y-%m-%dT%H:%M:%S"), ws, code))
        con.commit()
        if cur.rowcount == 0:
            raise ValueError(f"TC '{code}' tidak ditemukan di workspace '{ws}'")
    finally:
        con.close()
    return {"code": code, "workspace_id": ws, "status": "active"}


def reject_test_case(code, workspace_id=None):
    """Tolak dan hapus Draft TC di workspace aktif (hanya status='draft')."""
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    con = get_connection()
    try:
        row = con.execute(
            "SELECT id, status FROM test_cases WHERE workspace_id=? AND code=?",
            (ws, code),
        ).fetchone()
        if not row:
            raise ValueError(f"TC '{code}' tidak ditemukan di workspace '{ws}'")
        tc_id, status = row[0], row[1]
        if status != "draft":
            raise PermissionError(f"TC '{code}' berstatus '{status}' (hanya draft yang bisa ditolak)")
        for tbl in ("test_steps", "test_vars", "test_data"):
            con.execute(f"DELETE FROM {tbl} WHERE tc_id=?", (tc_id,))
        con.execute("DELETE FROM test_cases WHERE id=?", (tc_id,))
        con.commit()
    finally:
        con.close()
    return {"code": code, "workspace_id": ws, "status": "rejected"}


QA_NOTE_CATEGORIES = ("bug", "lesson", "note")
QA_NOTE_STATUSES = ("open", "resolved")


def _qa_note_row_to_dict(row) -> dict:
    return {
        "id": row[0],
        "workspace_id": row[1],
        "module": row[2] or "",
        "tc_code": row[3] or "",
        "category": row[4],
        "summary": row[5],
        "status": row[6],
        "created_at": row[7] or "",
        "updated_at": row[8] or "",
    }


def add_qa_note(summary, module="", tc_code="", category="note", workspace_id=None):
    """Add a workspace-scoped QA note (bug / lesson / note) for the QA tracker."""
    text = str(summary or "").strip()
    if not text:
        raise ValueError("summary wajib diisi")
    cat = str(category or "note").strip().lower()
    if cat not in QA_NOTE_CATEGORIES:
        raise ValueError(f"category harus salah satu dari: {', '.join(QA_NOTE_CATEGORIES)}")
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    mod = str(module or "").strip()
    code = str(tc_code or "").strip()
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    con = get_connection()
    try:
        cur = con.execute(
            "INSERT INTO qa_notes (workspace_id, module, tc_code, category, summary, status, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
            (ws, mod, code, cat, text, now, now),
        )
        note_id = cur.lastrowid
        con.commit()
        row = con.execute(
            "SELECT id, workspace_id, module, tc_code, category, summary, status, created_at, updated_at "
            "FROM qa_notes WHERE id = ? AND workspace_id = ?",
            (note_id, ws),
        ).fetchone()
    finally:
        con.close()
    return _qa_note_row_to_dict(row)


def list_qa_notes(status=None, category=None, module=None, limit=50, workspace_id=None):
    """List QA notes strictly filtered by workspace_id."""
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    q = (
        "SELECT id, workspace_id, module, tc_code, category, summary, status, created_at, updated_at "
        "FROM qa_notes WHERE workspace_id = ?"
    )
    params = [ws]
    if status:
        st = str(status).strip().lower()
        if st not in QA_NOTE_STATUSES:
            raise ValueError(f"status harus salah satu dari: {', '.join(QA_NOTE_STATUSES)}")
        q += " AND status = ?"
        params.append(st)
    if category:
        cat = str(category).strip().lower()
        if cat not in QA_NOTE_CATEGORIES:
            raise ValueError(f"category harus salah satu dari: {', '.join(QA_NOTE_CATEGORIES)}")
        q += " AND category = ?"
        params.append(cat)
    if module:
        q += " AND module = ?"
        params.append(str(module).strip())
    q += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, int(limit or 50)))
    con = get_connection()
    try:
        rows = con.execute(q, params).fetchall()
    finally:
        con.close()
    return [_qa_note_row_to_dict(r) for r in rows]


def update_qa_note_status(note_id, status, workspace_id=None):
    """Update status of a QA note ('open' | 'resolved') within active workspace."""
    st = str(status or "").strip().lower()
    if st not in QA_NOTE_STATUSES:
        raise ValueError(f"status harus salah satu dari: {', '.join(QA_NOTE_STATUSES)}")
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    con = get_connection()
    try:
        cur = con.execute(
            "UPDATE qa_notes SET status = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (st, now, int(note_id), ws),
        )
        con.commit()
        if cur.rowcount == 0:
            raise ValueError(f"QA note '{note_id}' tidak ditemukan di workspace '{ws}'")
        row = con.execute(
            "SELECT id, workspace_id, module, tc_code, category, summary, status, created_at, updated_at "
            "FROM qa_notes WHERE id = ? AND workspace_id = ?",
            (int(note_id), ws),
        ).fetchone()
    finally:
        con.close()
    return _qa_note_row_to_dict(row)


def delete_qa_note(note_id, workspace_id=None):
    """Delete a QA note strictly inside active workspace."""
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    con = get_connection()
    try:
        cur = con.execute(
            "DELETE FROM qa_notes WHERE id = ? AND workspace_id = ?",
            (int(note_id), ws),
        )
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()


_WS_VAR_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def list_workspace_vars(workspace_id=None, decrypt=False):
    """List workspace-level env vars/secrets (masked unless decrypt=True)."""
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    con = get_connection()
    try:
        rows = con.execute(
            "SELECT key, value, is_secret, updated_at FROM workspace_vars "
            "WHERE workspace_id = ? ORDER BY key",
            (ws,),
        ).fetchall()
    finally:
        con.close()
    out = []
    for key, raw_val, is_sec, updated_at in rows:
        val_str = "" if raw_val is None else str(raw_val)
        secret_flag = bool(is_sec) or secrets_crypto.is_sensitive_key(key) or val_str.startswith("enc:v1:")
        if decrypt:
            val_out = secrets_crypto.decrypt_value(val_str)
        else:
            val_out = "••••••••" if secret_flag else val_str
        out.append({
            "key": key,
            "value": val_out,
            "is_secret": secret_flag,
            "updated_at": updated_at or "",
        })
    return out


def set_workspace_var(key, value, is_secret=False, workspace_id=None):
    """Create or update a workspace-level env var/secret (encrypts secrets at rest)."""
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    clean_key = str(key or "").strip()
    if not _WS_VAR_KEY_RE.match(clean_key):
        raise ValueError("Invalid variable key (use letters, digits, underscores; start with a letter, max 64 chars)")
    val_str = "" if value is None else str(value)
    secret_flag = bool(is_secret) or secrets_crypto.is_sensitive_key(clean_key)
    stored = secrets_crypto.encrypt_value(val_str) if secret_flag else val_str
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    con = get_connection()
    try:
        con.execute(
            "INSERT INTO workspace_vars (workspace_id, key, value, is_secret, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(workspace_id, key) DO UPDATE SET "
            "value = excluded.value, is_secret = excluded.is_secret, updated_at = excluded.updated_at",
            (ws, clean_key, stored, 1 if secret_flag else 0, now),
        )
        con.commit()
    finally:
        con.close()
    return {
        "key": clean_key,
        "value": "••••••••" if secret_flag else val_str,
        "is_secret": secret_flag,
        "updated_at": now,
    }


def delete_workspace_var(key, workspace_id=None):
    """Delete a workspace-level env var/secret strictly inside active workspace."""
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    clean_key = str(key or "").strip()
    con = get_connection()
    try:
        cur = con.execute(
            "DELETE FROM workspace_vars WHERE workspace_id = ? AND key = ?",
            (ws, clean_key),
        )
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()


def run_permission(test_arg, workspace_id=None):
    """Boleh/tidaknya `run_tc.sh` menjalankan file test ini di workspace aktif.

    default → selalu boleh. Workspace lain → file harus terdaftar sebagai pytest_path
    TC milik workspace itu DAN statusnya bukan 'draft' (sudah disetujui tester).
    Return (ok: bool, message: str).
    """
    ws = (workspace_id or resolve_workspace()).strip() or "default"
    if ws == "default":
        return True, ""
    f = str(test_arg or "").split("::", 1)[0].strip()
    while f.startswith("./"):
        f = f[2:]
    con = get_connection()
    try:
        rows = con.execute(
            "SELECT tc.code, tc.status, d.value FROM test_data d "
            "JOIN test_cases tc ON tc.id = d.tc_id "
            "WHERE d.key = 'pytest_path' AND tc.workspace_id = ?", (ws,)).fetchall()
    finally:
        con.close()
    registered = []
    for code, status, raw in rows:
        try:
            path = json.loads(raw)
        except Exception:
            path = str(raw).strip('"')
        if str(path).split("::", 1)[0] == f:
            registered.append((code, status))
    if any(s != "draft" for _, s in registered):
        return True, ""
    if registered:
        codes = ", ".join(c for c, _ in registered)
        return False, (f"[GUARD] Draft TC ({codes}) di workspace '{ws}' belum disetujui. "
                       "Tampilkan draft ke user, tunggu persetujuan, lalu "
                       "db.approve_test_case(code) sebelum run.")
    return False, (f"[GUARD] '{f}' belum terdaftar sebagai TC di workspace '{ws}' "
                   f"(file milik workspace lain tidak boleh dijalankan). Buat script di "
                   f"tests/{ws}/, daftarkan draft via db.register_test_case(..., status='draft', "
                   "pytest_path=...), tampilkan draft ke user, setelah disetujui "
                   "db.approve_test_case(code), baru run.")
