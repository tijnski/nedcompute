#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
export HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_TELEMETRY=1
exec timeout 720 /venv/main/bin/python deploy.py stage
