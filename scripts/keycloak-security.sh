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
#     - the Lens login pages and account pages, with the name from KEYCLOAK_APP_NAME (default: APP_NAME)
#     - two-step sign-in stays optional: members can add an authenticator app themselves
#       (Account & security in the site's menu). To require it, see README "Security".
#
# Run in a terminal, it asks for the Keycloak admin username, password and one-time code (Enter
# keeps the login from .env). Without a terminal (the deploy) it uses KEYCLOAK_ADMIN_USER /
# KEYCLOAK_ADMIN_PASSWORD from .env. It talks to Keycloak's admin API on its local port, so it
# runs on the server itself (or locally against the dev Keycloak); needs python3.
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE="docker compose"
[ -f deploy.env ] && COMPOSE="$COMPOSE --env-file .env --env-file deploy.env"

kc_env() { $COMPOSE exec -T keycloak printenv "$1" 2>/dev/null || true; }

KC_URL="$(kc_env KC_HOSTNAME_ADMIN)"
[ -n "$KC_URL" ] || { echo "Keycloak is not running, or has no KC_HOSTNAME_ADMIN." >&2; exit 1; }

KC_URL="$KC_URL" KEYCLOAK_APP_NAME="$(kc_env KEYCLOAK_APP_NAME)" \
ENV_ADMIN_USER="$(kc_env KC_BOOTSTRAP_ADMIN_USERNAME)" ENV_ADMIN_PASSWORD="$(kc_env KC_BOOTSTRAP_ADMIN_PASSWORD)" \
  python3 scripts/keycloak_admin.py "${@:-security}"
