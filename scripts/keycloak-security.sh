#!/usr/bin/env bash
# Applies Lens's Keycloak security settings to the running Keycloak. Safe to run again; the deploy
# runs it after every start.
#
#   master realm (Keycloak's own admins)
#     - its address becomes the local admin port (KC_HOSTNAME_ADMIN), so the admin console works
#       through the SSH tunnel while nginx blocks /admin and /realms/master from the internet
#     - brute-force protection on
#   lens realm (the site's members)
#     - password policy: at least 10 characters, not the username or email (asked at the next
#       password change; current passwords keep working)
#     - brute-force protection: 10 wrong passwords lock the account for a while, growing to 15 min
#     - the Lens login pages, with the site name from APP_NAME
#     - two-step sign-in stays optional: members can add an authenticator app themselves
#       (Account & security in the site's menu). To require it, see README "Security".
#
# Run in a terminal, it asks for the Keycloak admin login (Enter keeps the one from .env).
# Without a terminal (the deploy) it uses KEYCLOAK_ADMIN_USER / KEYCLOAK_ADMIN_PASSWORD from .env.
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE="docker compose"
[ -f deploy.env ] && COMPOSE="$COMPOSE --env-file .env --env-file deploy.env"

admin_user="" admin_password=""
if [ -t 0 ]; then
  read -rp "Keycloak admin username (Enter = from .env): " admin_user
  read -rsp "Keycloak admin password (Enter = from .env): " admin_password; echo
fi

# The password goes in on stdin, not on a command line other users of the server could see.
printf '%s\n' "$admin_password" | $COMPOSE exec -T -e ADMIN_USER="$admin_user" keycloak sh -c '
  set -e
  IFS= read -r ADMIN_PASSWORD || true
  ADMIN_USER="${ADMIN_USER:-$KC_BOOTSTRAP_ADMIN_USERNAME}"
  ADMIN_PASSWORD="${ADMIN_PASSWORD:-$KC_BOOTSTRAP_ADMIN_PASSWORD}"
  K=/opt/keycloak/bin/kcadm.sh; CFG=/tmp/kcadm-security.config; C="--config $CFG"
  trap "rm -f $CFG /tmp/kcadm-security.err" EXIT

  # Keycloak may still be starting after a deploy: wait up to ~2 minutes.
  ok=""
  for _ in $(seq 1 40); do
    if $K config credentials $C --server http://localhost:8080 --realm master \
         --user "$ADMIN_USER" --password "$ADMIN_PASSWORD" \
         >/dev/null 2>/tmp/kcadm-security.err; then ok=1; break; fi
    if grep -q "Invalid user credentials" /tmp/kcadm-security.err; then
      echo "Keycloak did not accept the admin username or password. On the server, run" \
           "make keycloak-security and type the admin login when asked." >&2
      exit 1
    fi
    sleep 3
  done
  [ -n "$ok" ] || { cat /tmp/kcadm-security.err >&2; echo "Keycloak did not answer." >&2; exit 1; }

  if [ -n "${KC_HOSTNAME_ADMIN:-}" ]; then
    $K update realms/master $C -s "attributes.frontendUrl=$KC_HOSTNAME_ADMIN"
  fi
  $K update realms/master $C -s bruteForceProtected=true -s failureFactor=5 \
     -s waitIncrementSeconds=60 -s maxFailureWaitSeconds=900 -s maxDeltaTimeSeconds=43200

  $K update realms/lens $C \
     -s "passwordPolicy=length(10) and notUsername and notEmail" \
     -s bruteForceProtected=true -s permanentLockout=false -s failureFactor=10 \
     -s waitIncrementSeconds=60 -s maxFailureWaitSeconds=900 -s maxDeltaTimeSeconds=43200 \
     -s loginTheme=lens -s "displayName=${APP_NAME:-Lens}"
'
echo "Keycloak security settings applied."
