#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

# Render mounts the persistent disk only at runtime. Seed it from the deployed
# repository copy only when a target does not already exist; never replace disk data.
mkdir -p /var/data
if [[ ! -e /var/data/db.sqlite3 && -e db.sqlite3 ]]; then
  cp db.sqlite3 /var/data/db.sqlite3
fi

mkdir -p /var/data/media
if [[ -d media && -z "$(find /var/data/media -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  cp -a media/. /var/data/media/
fi

mkdir -p /var/data/chroma_db/chroma_store
if [[ -d chroma_db/chroma_store && -z "$(find /var/data/chroma_db/chroma_store -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  cp -a chroma_db/chroma_store/. /var/data/chroma_db/chroma_store/
fi

python manage.py migrate --noinput
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT}" --workers 1 --timeout 120
