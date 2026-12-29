#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
trap 'echo "Backup failed" >&2' ERR
exec 2>/dev/null
for name in PGHOST PGPORT PGDATABASE PGUSER PGPASSWORD AGE_RECIPIENT R2_ENDPOINT R2_BUCKET AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY; do
  [[ -n "${!name:-}" ]] || exit 1
done
[[ "$R2_ENDPOINT" == https://*.r2.cloudflarestorage.com && "$AGE_RECIPIENT" == age1* ]] || exit 1
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
export PGSSLMODE=verify-full PGSSLROOTCERT=system PGCONNECT_TIMEOUT=15
export AWS_DEFAULT_REGION=auto AWS_EC2_METADATA_DISABLED=true
pg_dump -w -Fc --schema=public --lock-wait-timeout=30s | age -r "$AGE_RECIPIENT" -o public.dump.age || exit 1
unset PGPASSWORD
[[ -s public.dump.age ]] || exit 1
sha256sum public.dump.age > public.sha256 || exit 1
export TZ=Asia/Tokyo
stamp=$(date +%Y-%m-%dT%H%M%S)-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}
tiers=(daily)
if [[ $(date +%u) == 7 ]]; then tiers+=(weekly); fi
if [[ $(date +%d) == 01 ]]; then tiers+=(monthly); fi
r2() { aws --endpoint-url "$R2_ENDPOINT" s3 "$@" --only-show-errors; }
for tier in "${tiers[@]}"; do
  dest="s3://$R2_BUCKET/$tier/$stamp"
  r2 cp public.dump.age "$dest/public.dump.age" || exit 1
  r2 cp "$dest/public.dump.age" - | cmp -s public.dump.age - || exit 1
  r2 cp public.sha256 "$dest/public.sha256" || exit 1
done
echo "Encrypted backup verified"
