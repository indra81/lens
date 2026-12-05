#!/usr/bin/env bash
# Sets the web addresses the site's Keycloak client (lens-web) accepts: where Keycloak may send
# people back after signing in and out. Needed when the site moves to another domain; give the
# new and the old domain while moving, only the new one afterwards.
#
#   scripts/keycloak-urls.sh aporrhetaesoterika.xyz lens.missiv.online
#
# Asks for the Keycloak admin login like scripts/keycloak-security.sh (username, password,
# one-time code).
set -euo pipefail
[ $# -ge 1 ] || { echo "Usage: $0 <site domain> [more domains...]" >&2; exit 1; }
for d in "$@"; do
  [[ "$d" =~ ^[a-z0-9.-]+$ ]] || { echo "Not a domain: $d" >&2; exit 1; }
done
exec "$(dirname "$0")/keycloak-security.sh" urls "$@"
