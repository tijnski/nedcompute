#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
exec "${NETCOMPUTE_PYTHON:-python3}" qualify.py benchmark "$@"
