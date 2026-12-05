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
# Logs in with the admin user from .env (KEYCLOAK_ADMIN_USER / KEYCLOAK_ADMIN_PASSWORD).
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE="docker compose"
[ -f deploy.env ] && COMPOSE="$COMPOSE --env-file .env --env-file deploy.env"

$COMPOSE exec -T keycloak sh -c '
  set -e
  K=/opt/keycloak/bin/kcadm.sh; CFG=/tmp/kcadm-security.config; C="--config $CFG"
  trap "rm -f $CFG /tmp/kcadm-security.err" EXIT

  # Keycloak may still be starting after a deploy: wait up to ~2 minutes.
  ok=""
  for _ in $(seq 1 40); do
    if $K config credentials $C --server http://localhost:8080 --realm master \
         --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" \
         >/dev/null 2>/tmp/kcadm-security.err; then ok=1; break; fi
    if grep -q "Invalid user credentials" /tmp/kcadm-security.err; then
      echo "The admin login in .env (KEYCLOAK_ADMIN_USER / KEYCLOAK_ADMIN_PASSWORD) does not match" \
           "Keycloak: see README, \"Keycloak admin console\"." >&2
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
