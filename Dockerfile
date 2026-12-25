FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MAHYRAI_ENV=staging \
    MAHYRAI_HOST=0.0.0.0 \
    MAHYRAI_PORT=8001

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000 8001

CMD ["sh", "-c", "exec uvicorn dashboard.app:app --host ${MAHYRAI_HOST:-0.0.0.0} --port ${MAHYRAI_PORT:-8001}"]
