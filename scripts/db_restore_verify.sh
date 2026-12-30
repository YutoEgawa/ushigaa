#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
export PATH="/opt/homebrew/opt/postgresql@17/bin:/opt/homebrew/bin:$PATH"
exec "${USHIGAA_PYTHON:-$(dirname "$0")/../.venv/bin/python}" -B "$(dirname "$0")/db_archive.py" verify
