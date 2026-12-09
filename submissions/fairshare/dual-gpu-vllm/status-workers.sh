#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
exec /venv/main/bin/python deploy.py status "$@"
