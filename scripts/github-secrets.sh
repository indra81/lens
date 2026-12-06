#!/usr/bin/env bash
# Copies the deploy configuration from a local .env into the GitHub repository's Actions
# secrets and variables, plus the Drive service account key. The deploy writes the server's
# .env from these (see .github/workflows/deploy.yml).
#
#   gh auth login                       # once, with your personal GitHub account
#   scripts/github-secrets.sh           # reads .env
#   scripts/github-secrets.sh .env.production
#
# Values go to gh over stdin, so they never appear in the process list or shell history.
# Empty values are skipped. Run it again after changing a value, then push a new tag
# (or redeploy the current one) to put it on the server.
set -euo pipefail

ENV_FILE=${1:-.env}
KEY_FILE=secrets/drive-service-account.json

SECRETS="POSTGRES_PASSWORD KEYCLOAK_DB_PASSWORD KEYCLOAK_ADMIN_PASSWORD LENS_INGEST_CLIENT_SECRET
         URL_SIGNING_SECRET GOOGLE_DRIVE_API_KEY GEMINI_API_KEY ACOUSTID_API_KEY"
VARIABLES="APP_NAME KEYCLOAK_APP_NAME APP_DOMAIN AUTH_DOMAIN OLD_DOMAINS POSTGRES_USER KEYCLOAK_ADMIN_USER GEMINI_MODEL
           DRIVE_ROOT_FOLDER_ID DRIVE_SYNC_MINUTES
           BACKUP_S3_BUCKET ALERT_EMAIL_TO GMAIL_SENDER"

cd "$(dirname "$0")/.."
[ -f "$ENV_FILE" ] || { echo "No $ENV_FILE" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "Run 'gh auth login' first" >&2; exit 1; }

# Reads KEY=VALUE lines without running the file as shell code.
value_of() {
  local line value=""
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in "$1="*) value=${line#*=} ;; esac
  done < "$ENV_FILE"
  # Strip one pair of surrounding quotes.
  case "$value" in \"*\") value=${value:1:${#value}-2} ;; \'*\') value=${value:1:${#value}-2} ;; esac
  printf '%s' "$value"
}

echo "Repository: $(gh repo view --json nameWithOwner -q .nameWithOwner)"
for name in $SECRETS; do
  value=$(value_of "$name")
  if [ -n "$value" ]; then
    printf '%s' "$value" | gh secret set "$name" && echo "  secret   $name"
  else
    echo "  skipped  $name (empty)"
  fi
done
for name in $VARIABLES; do
  value=$(value_of "$name")
  if [ -n "$value" ]; then
    printf '%s' "$value" | gh variable set "$name" && echo "  variable $name"
  else
    echo "  skipped  $name (empty)"
  fi
done
if [ -f "$KEY_FILE" ]; then
  gh secret set DRIVE_SERVICE_ACCOUNT_JSON < "$KEY_FILE" && echo "  secret   DRIVE_SERVICE_ACCOUNT_JSON"
fi
if [ -f secrets/gmail-service-account.json ]; then
  gh secret set GMAIL_SERVICE_ACCOUNT_JSON < secrets/gmail-service-account.json && echo "  secret   GMAIL_SERVICE_ACCOUNT_JSON"
fi
echo "Done."
