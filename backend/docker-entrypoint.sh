#!/bin/sh
# Apply pending migrations, optionally load the Misrata sample data, then start the API.
set -e

if [ "${SEED_SAMPLE_DATA:-false}" = "true" ]; then
  python migrate.py --seed      # migrations + idempotent sample data
elif [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  python migrate.py
fi

# One worker only: the APScheduler jobs run inside the API process.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1 \
  --proxy-headers --forwarded-allow-ips='*'
