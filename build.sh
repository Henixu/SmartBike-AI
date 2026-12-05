#!/usr/bin/env bash
# Render build step: install deps, collect static files, apply migrations to the Neon database.
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput
