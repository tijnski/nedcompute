#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
exec "${NETCOMPUTE_PYTHON:-python3}" deploy.py health "$@"
