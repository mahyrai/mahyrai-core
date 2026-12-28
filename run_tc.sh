#!/bin/sh
# Jalankan satu TC dengan capability set tertentu lewat CLI.
# Pemakaian: ./run_tc.sh <caps> <test_file>
# Setara dengan tombol ▶ di dashboard (dashboard/app.py _run_thread) — run CLI
# JUGA tercatat: result.xml + meta.json ditulis ke dashboard/runs/ sehingga
# ever_passed & History per TC ikut terisi (meta.source = "cli").
set -u
if [ "$#" -lt 1 ]; then
    echo "Usage: sh run_tc.sh [caps] <test_file>" >&2
    exit 2
fi
if [ "$#" -eq 1 ]; then
    CAPS_ARG="web"
    TEST_ARG="$1"
else
    CAPS_ARG="$1"
    TEST_ARG="$2"
fi
export CAPS="$CAPS_ARG"
export PYTHONUNBUFFERED=1
cd "$(dirname "$0")"
# Draft-gate & isolasi workspace (workspace non-default hanya boleh run TC yang sudah disetujui)
.venv/bin/python workspace_guard.py "$TEST_ARG" || exit 3
RUN_ID="$(date +%Y%m%d-%H%M%S)-cli$$"
# Simpan run di folder runs milik environment aktif (dev = dashboard/runs/dev, staging = dashboard/runs/staging) supaya
# muncul di History dashboard environment yang sama.
RUNS_BASE="$(.venv/bin/python -c 'from config.environments import get_runs_dir; print(get_runs_dir())')"
export MAHYRAI_RUN_DIR="${MAHYRAI_RUN_DIR:-$RUNS_BASE/$RUN_ID}"
mkdir -p "$MAHYRAI_RUN_DIR"
STARTED=$(date +%s)
RC_FILE="$MAHYRAI_RUN_DIR/.rc"
(
    .venv/bin/python -u -m pytest -v -s --color=no -p no:cacheprovider -x \
        --junitxml="$MAHYRAI_RUN_DIR/result.xml" "$TEST_ARG" 2>&1
    echo $? > "$RC_FILE"
) | tee "$MAHYRAI_RUN_DIR/output.log"
RC=$(cat "$RC_FILE" 2>/dev/null || echo 1)
rm -f "$RC_FILE"
# meta.json ditulis HANYA di akhir (tak pernah "running") — run yang dibunuh
# paksa tidak meninggalkan status basi yang memblokir run dashboard (guard 409).
MAHYRAI_RC=$RC MAHYRAI_STARTED=$STARTED MAHYRAI_DURATION=$(( $(date +%s) - STARTED )) \
MAHYRAI_TEST="$TEST_ARG" MAHYRAI_CAPS="$CAPS_ARG" \
    .venv/bin/python record_cli_run.py || true
exit $RC
