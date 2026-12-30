#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  echo "旧R2ジョブは未対応です。Macの手順を確認してください。" >&2
  exit 1
fi
export PATH="/opt/homebrew/opt/postgresql@17/bin:/opt/homebrew/bin:$PATH"
python="${USHIGAA_PYTHON:-$(dirname "$0")/../.venv/bin/python}"
[[ -x "$python" ]] || { echo "準備できていません。Pythonの環境を確認してください。"; exit 1; }
exec "$python" -B "$(dirname "$0")/db_archive.py" "$@"
