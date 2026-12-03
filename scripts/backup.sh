#!/usr/bin/env bash
# Nightly backup: both databases (lens and keycloak) and the media volume, uploaded to S3.
#
#   scripts/backup.sh                 # dump, upload to s3://$BACKUP_S3_BUCKET/lens/<time>/, clean up
#   scripts/backup.sh --keep-local    # also keep backups/<time>/ (without a bucket: only that)
#
# Restore one with scripts/restore.sh. The two databases are dumped one right after the other and
# are restored together: notes and tags in lens point at Keycloak users.
# Uploading uses the EC2 instance's IAM role (no keys on the server); see README "Backups".
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

keep_local=false
[ "${1:-}" = "--keep-local" ] && keep_local=true

# BACKUP_S3_BUCKET from the environment or .env (read, not sourced).
bucket=${BACKUP_S3_BUCKET:-$(sed -n 's/^BACKUP_S3_BUCKET=//p' .env 2>/dev/null | tail -1)}
if [ -z "$bucket" ] && ! $keep_local; then
  echo "BACKUP_S3_BUCKET is not set (GitHub variable / .env); use --keep-local for a local copy only" >&2
  exit 1
fi

compose=(docker compose)
[ -f deploy.env ] && compose+=(--env-file .env --env-file deploy.env)

stamp=$(date -u +%Y-%m-%dT%H%MZ)
dir=backups/$stamp
mkdir -p "$dir"
chmod 700 backups "$dir"
cleanup() { $keep_local || rm -rf "$dir"; }
trap cleanup EXIT

echo "$(date -u +%FT%TZ) backup $stamp"
for db in lens keycloak; do
  "${compose[@]}" exec -T db sh -c "pg_dump -U \"\$POSTGRES_USER\" -d $db -Fc" > "$dir/$db.dump"
done
# Thumbnails, screenshots and covers are JPEGs already: no point compressing.
"${compose[@]}" exec -T api tar -C /data/media -cf - . > "$dir/media.tar"

for f in lens.dump keycloak.dump media.tar; do
  [ -s "$dir/$f" ] || { echo "$f is empty, not uploading" >&2; exit 1; }
done
ls -lh "$dir"

if [ -n "$bucket" ]; then
  aws s3 cp --recursive --only-show-errors "$dir" "s3://$bucket/lens/$stamp/"
  echo "uploaded to s3://$bucket/lens/$stamp/"
fi
