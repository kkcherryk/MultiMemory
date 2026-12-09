#!/bin/sh
# Starts the API. Hosts such as Render set PORT; locally it is 8000.
set -e
if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
  # Safe with several copies starting at once: alembic/env.py takes a lock first.
  alembic upgrade head
fi
# FORWARDED_ALLOW_IPS: which proxies may say who the real visitor is (X-Forwarded-For). Behind a
# host's load balancer set it to "*"; with no proxy in front, keep the default.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
  --workers "${WEB_CONCURRENCY:-1}"
