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
#     - the Lens login pages
#     - every member with the admin role who has no authenticator app yet sets one up at the next
#       sign-in (not on a local Keycloak); other members can add one themselves (Account & security
#       in the site's menu)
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
     -s loginTheme=lens

  # Local development (Keycloak on http://localhost) keeps test accounts without 2FA.
  case "$KC_HOSTNAME" in http://localhost*) echo "Local Keycloak: admins not asked for 2FA."; exit 0;; esac
  for id in $($K get roles/admin/users $C -r lens --fields id --format csv --noquotes); do
    if ! $K get "users/$id/credentials" $C -r lens --fields type --format csv --noquotes | grep -qx otp; then
      $K update "users/$id" $C -r lens -s "requiredActions=[\"CONFIGURE_TOTP\"]"
      echo "Admin $($K get "users/$id" $C -r lens --fields username --format csv --noquotes):" \
           "sets up an authenticator app at the next sign-in."
    fi
  done
'
echo "Keycloak security settings applied."
