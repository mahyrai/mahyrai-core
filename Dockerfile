FROM python:3.12-slim

ARG INSTALL_PLAYWRIGHT=0

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MAHYRAI_ENV=staging \
    MAHYRAI_HOST=0.0.0.0 \
    MAHYRAI_PORT=8001

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN if [ "$INSTALL_PLAYWRIGHT" = "1" ]; then \
        apt-get update && apt-get install -y --no-install-recommends ffmpeg && \
        rm -rf /var/lib/apt/lists/* && \
        playwright install --with-deps chromium; \
    fi

COPY . .

RUN adduser --disabled-password --gecos "" mahyra && \
    mkdir -p data dashboard/runs dashboard/ai dashboard/ai_workspaces && \
    chown -R mahyra:mahyra /app

USER mahyra

EXPOSE 8000 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD sh -c 'python -c "import os, urllib.request; urllib.request.urlopen(\"http://127.0.0.1:\" + os.getenv(\"MAHYRAI_PORT\", \"8001\") + \"/login\", timeout=4)"'

CMD ["sh", "-c", "exec uvicorn dashboard.app:app --host ${MAHYRAI_HOST:-0.0.0.0} --port ${MAHYRAI_PORT:-8001}"]
