#!/usr/bin/env bash
# Sets the web addresses the site's Keycloak client (lens-web) accepts: where Keycloak may send
# people back after signing in and out. Needed when the site moves to another domain; give the
# new and the old domain while moving, only the new one afterwards.
#
#   scripts/keycloak-urls.sh aporrhetaesoterika.xyz lens.missiv.online
#
# Runs kcadm inside the Keycloak container with the admin login from .env.
set -euo pipefail
[ $# -ge 1 ] || { echo "Usage: $0 <site domain> [more domains...]" >&2; exit 1; }
cd "$(dirname "$0")/.."
COMPOSE="docker compose"
[ -f deploy.env ] && COMPOSE="$COMPOSE --env-file .env --env-file deploy.env"

redirects="" origins="" logout=""
for d in "$@"; do
  [[ "$d" =~ ^[a-z0-9.-]+$ ]] || { echo "Not a domain: $d" >&2; exit 1; }
  redirects+="${redirects:+,}\"https://$d/*\""
  origins+="${origins:+,}\"https://$d\""
  logout+="${logout:+##}https://$d/*"
done

$COMPOSE exec -T -e REDIRECTS="[$redirects]" -e ORIGINS="[$origins]" -e LOGOUT="$logout" keycloak sh -c '
  set -e
  K=/opt/keycloak/bin/kcadm.sh; C="--config /tmp/kcadm-urls.config"
  $K config credentials $C --server http://localhost:8080 --realm master \
     --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD"
  ID=$($K get clients $C -r lens -q clientId=lens-web --fields id --format csv --noquotes)
  $K update "clients/$ID" $C -r lens -s "redirectUris=$REDIRECTS" -s "webOrigins=$ORIGINS" \
     -s "attributes.\"post.logout.redirect.uris\"=$LOGOUT"
  rm -f /tmp/kcadm-urls.config
'
echo "lens-web now accepts: $*"
