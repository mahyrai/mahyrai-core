#!/bin/sh
# Jalankan satu TC dengan capability set tertentu lewat CLI.
# Pemakaian: ./run_tc.sh <caps> <test_file>
# Setara dengan tombol ▶ di dashboard (dashboard/app.py _run_thread) — run CLI
# JUGA tercatat: result.xml + meta.json ditulis ke dashboard/runs/ sehingga
# ever_passed & History per TC ikut terisi (meta.source = "cli").
set -u
CAPS_ARG="$1"
TEST_ARG="$2"
export CAPS="$CAPS_ARG"
export PYTHONUNBUFFERED=1
cd "$(dirname "$0")"
RUN_ID="$(date +%Y%m%d-%H%M%S)-cli$$"
export MAHYRAI_RUN_DIR="${MAHYRAI_RUN_DIR:-$PWD/dashboard/runs/$RUN_ID}"
mkdir -p "$MAHYRAI_RUN_DIR"
STARTED=$(date +%s)
.venv/bin/python -u -m pytest -v -s --color=no -p no:cacheprovider -x \
    --junitxml="$MAHYRAI_RUN_DIR/result.xml" "$TEST_ARG"
RC=$?
# meta.json ditulis HANYA di akhir (tak pernah "running") — run yang dibunuh
# paksa tidak meninggalkan status basi yang memblokir run dashboard (guard 409).
MAHYRAI_RC=$RC MAHYRAI_STARTED=$STARTED MAHYRAI_DURATION=$(( $(date +%s) - STARTED )) \
MAHYRAI_TEST="$TEST_ARG" MAHYRAI_CAPS="$CAPS_ARG" \
    .venv/bin/python record_cli_run.py || true
exit $RC
