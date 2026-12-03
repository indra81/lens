#!/usr/bin/env bash
# Restores a backup made by scripts/backup.sh.
#
#   scripts/restore.sh 2026-12-03T0330Z           # from s3://$BACKUP_S3_BUCKET/lens/<time>/
#   scripts/restore.sh backups/2026-12-03T0330Z   # from a local folder
#   ... --check                                    # restore into scratch databases, compare, drop
#
# Without --check this REPLACES the lens and keycloak databases and adds the media back:
# api, worker and keycloak are stopped meanwhile (the worker finishes its current video).
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

src=${1:?Usage: scripts/restore.sh <time or folder> [--check]}
check=false
[ "${2:-}" = "--check" ] && check=true

compose=(docker compose)
[ -f deploy.env ] && compose+=(--env-file .env --env-file deploy.env)

if [ -d "$src" ]; then
  dir=$src
else
  bucket=${BACKUP_S3_BUCKET:-$(sed -n 's/^BACKUP_S3_BUCKET=//p' .env 2>/dev/null | tail -1)}
  [ -n "$bucket" ] || { echo "BACKUP_S3_BUCKET is not set" >&2; exit 1; }
  dir=backups/$src
  mkdir -p "$dir" && chmod 700 backups "$dir"
  aws s3 cp --recursive --only-show-errors "s3://$bucket/lens/$src/" "$dir"
fi
for f in lens.dump keycloak.dump media.tar; do
  [ -s "$dir/$f" ] || { echo "Missing $dir/$f" >&2; exit 1; }
done

sql() { "${compose[@]}" exec -T db sh -c "psql -U \"\$POSTGRES_USER\" -d $1 -At -c \"$2\""; }
counts() {
  echo "  $1: $(sql "$1" "SELECT count(*) FROM videos") videos," \
       "$(sql "$1" "SELECT count(*) FROM transcript_segments") transcript lines," \
       "$(sql "$1" "SELECT count(*) FROM notes") notes"
  echo "  $2: $(sql "$2" "SELECT count(*) FROM user_entity") Keycloak users"
}
# Owners are kept (lens and keycloak exist on every install), so Keycloak can use its tables.
restore() { "${compose[@]}" exec -T db sh -c "pg_restore -U \"\$POSTGRES_USER\" -d $1 --clean --if-exists --exit-on-error" < "$2"; }

if $check; then
  echo "Restoring $dir into scratch databases"
  for db in lens keycloak; do
    "${compose[@]}" exec -T db sh -c "dropdb -U \"\$POSTGRES_USER\" --if-exists ${db}_check && createdb -U \"\$POSTGRES_USER\" ${db}_check"
    restore "${db}_check" "$dir/$db.dump"
  done
  echo "Backup:"; counts lens_check keycloak_check
  echo "Now:";    counts lens keycloak
  for db in lens keycloak; do "${compose[@]}" exec -T db sh -c "dropdb -U \"\$POSTGRES_USER\" ${db}_check"; done
  tar -tf "$dir/media.tar" | grep -c '\.jpg$' | sed 's/^/  media files in backup: /'
  echo "Check passed; nothing was changed."
  exit 0
fi

echo "Replacing the lens and keycloak databases with $dir"
"${compose[@]}" stop -t 600 worker
"${compose[@]}" stop api keycloak
restore lens "$dir/lens.dump"
restore keycloak "$dir/keycloak.dump"
# A video that was being processed when the backup was made starts again.
sql lens "UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL WHERE status = 'running'" >/dev/null
"${compose[@]}" run --rm --no-deps -T --user root api tar -C /data/media -xf - < "$dir/media.tar"
"${compose[@]}" start keycloak api worker
counts lens keycloak
echo "Restored. Remove $dir when you no longer need it."
