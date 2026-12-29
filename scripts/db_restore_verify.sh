#!/usr/bin/env bash
# Only restore into a new, disposable container with networking disabled.
set +x
set -euo pipefail
umask 077
[[ $# == 2 && -f "$2" ]] || { echo "Usage: bash db_restore_verify.sh DIRECTORY IDENTITY"; exit 1; }
key=$(realpath "$2")
cd "$1"
expected=$(awk 'NR==1 {print $1}' public.sha256) || exit 1
actual=$(shasum -a 256 public.dump.age | cut -d' ' -f1) || exit 1
if [[ ! "$expected" =~ ^[0-9a-f]{64}$ || "$expected" != "$actual" ]]; then
  echo "Checksum verification failed" >&2
  exit 1
fi
container=$(docker run --rm -d --network none -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17)
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT
db() { docker exec -i "$container" "$@" 2>/dev/null; }
for i in {1..60}; do
  if db pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  if [[ "$i" == 60 ]]; then exit 1; fi
  sleep 1
done
db psql -X -U postgres -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
CREATE ROLE anon;
CREATE ROLE authenticated;
CREATE ROLE service_role;
CREATE SCHEMA extensions;
CREATE EXTENSION "uuid-ossp" WITH SCHEMA extensions;
CREATE EXTENSION pgcrypto WITH SCHEMA extensions;
DROP SCHEMA public;
SQL
age -d -i "$key" public.dump.age 2>/dev/null | db pg_restore -U postgres -d postgres --exit-on-error --no-owner || exit 1
db psql -X -U postgres -v ON_ERROR_STOP=1 <<'SQL'
SELECT count(*) AS active FROM public.active_legislators;
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM public.active_legislators)
     OR NOT EXISTS (SELECT FROM pg_policies WHERE schemaname='public')
     OR EXISTS (SELECT FROM pg_tables WHERE schemaname='public' AND NOT rowsecurity)
  THEN RAISE EXCEPTION 'Restore checks failed'; END IF;
END $$;
SELECT count(*) AS tables, count(*) FILTER (WHERE rowsecurity) AS rls_tables FROM pg_tables WHERE schemaname='public';
SELECT count(*) AS policies FROM pg_policies WHERE schemaname='public';
SELECT count(*) AS indexes FROM pg_indexes WHERE schemaname='public';
SELECT count(*) AS constraints FROM pg_constraint WHERE connamespace='public'::regnamespace;
SELECT format('SELECT %L AS relation, count(*) AS rows FROM public.%I', tablename, tablename)
FROM pg_tables WHERE schemaname='public' ORDER BY tablename \gexec
SQL
