#!/bin/sh
set -e

ENV_NAME="${1:-dev}"
case "$ENV_NAME" in
  dev|staging|production) ;;
  prod) ENV_NAME="production" ;;
  stage) ENV_NAME="staging" ;;
  *)
    echo "Usage: sh run_server.sh [dev|staging|production]" >&2
    exit 1
    ;;
esac

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

if [ -f ".env.$ENV_NAME" ]; then
  set -a
  # shellcheck disable=SC1090
  . "./.env.$ENV_NAME"
  set +a
elif [ -f ".env.${ENV_NAME}.example" ]; then
  set -a
  # shellcheck disable=SC1090
  . "./.env.${ENV_NAME}.example"
  set +a
fi

export MAHYRAI_ENV="$ENV_NAME"
HOST="${MAHYRAI_HOST:-127.0.0.1}"
PORT="${MAHYRAI_PORT:-8000}"

if [ -x ".venv/bin/uvicorn" ]; then
  UVICORN=".venv/bin/uvicorn"
else
  UVICORN="uvicorn"
fi

echo "Starting mahyrAI [$MAHYRAI_ENV] on http://$HOST:$PORT"
exec "$UVICORN" dashboard.app:app --host "$HOST" --port "$PORT"
