#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
[[ -f config.env ]] || { echo 'Copy config.env.example to config.env and confirm the settings'; exit 1; }
set -a
source config.env
set +a
source /usr/cloudberry-db/cloudberry-env.sh
exec python3 load.py --execute
