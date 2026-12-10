#!/usr/bin/env python3
"""Changes Lens's Keycloak through its admin API, on Keycloak's local admin port. Commands:

  security          the security settings (scripts/keycloak-security.sh explains them)
  urls DOMAIN...    the web addresses the site's client (lens-web) accepts (scripts/keycloak-urls.sh)

Signs in to the master realm as a Keycloak admin. In a terminal it asks for the username,
password and, for an admin with two-step sign-in, the one-time code; without a terminal (the
deploy) it uses the admin login from .env, passed in by the shell script.

Environment (set by the shell scripts): KC_URL (Keycloak's local admin address), KEYCLOAK_APP_NAME,
ENV_ADMIN_USER, ENV_ADMIN_PASSWORD.
"""

import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ["KC_URL"].rstrip("/")


def call(method: str, path: str, token: str | None = None, body=None, form=None):
    data, headers = None, {}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as res:
        raw = res.read()
    return json.loads(raw) if raw else None


def ask_login() -> tuple[str, str, str]:
    env_user, env_password = os.environ.get("ENV_ADMIN_USER", ""), os.environ.get("ENV_ADMIN_PASSWORD", "")
    if not sys.stdin.isatty():
        return env_user, env_password, ""
    user = input("Keycloak admin username (Enter = from .env): ").strip() or env_user
    password = getpass.getpass("Keycloak admin password (Enter = from .env): ") or env_password
    code = input("One-time code from your authenticator app (Enter if none): ").strip()
    return user, password, code


def sign_in(user: str, password: str, code: str) -> str:
    form = {"grant_type": "password", "client_id": "admin-cli", "username": user, "password": password}
    if code:
        form["totp"] = code
    # Keycloak may still be starting after a deploy: wait up to ~2 minutes.
    for _ in range(40):
        try:
            return call("POST", "/realms/master/protocol/openid-connect/token", form=form)["access_token"]
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 401):
                sys.exit("Keycloak did not accept the admin login (username, password or one-time code)."
                         " After quick wrong tries Keycloak locks the account for a minute: wait, then run"
                         " the make command again on the server and type the admin login when asked.")
            time.sleep(3)
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(3)
    sys.exit(f"Keycloak did not answer on {BASE}.")


def update_realm(token: str, realm: str, changes: dict, attributes: dict | None = None) -> None:
    rep = call("GET", f"/admin/realms/{realm}", token)
    rep.update(changes)
    if attributes:
        rep.setdefault("attributes", {}).update(attributes)
    call("PUT", f"/admin/realms/{realm}", token, body=rep)


def set_urls(token: str, domains: list[str]) -> None:
    """Where Keycloak may send people back after signing in and out, for each site domain."""
    client = call("GET", "/admin/realms/lens/clients?clientId=lens-web", token)[0]
    client["redirectUris"] = [f"https://{d}/*" for d in domains]
    client["webOrigins"] = [f"https://{d}" for d in domains]
    client.setdefault("attributes", {})["post.logout.redirect.uris"] = "##".join(f"https://{d}/*" for d in domains)
    call("PUT", f"/admin/realms/lens/clients/{client['id']}", token, body=client)
    print("lens-web now accepts: " + " ".join(domains))


def security(token: str) -> None:
    lockout = {"bruteForceProtected": True, "permanentLockout": False, "waitIncrementSeconds": 60,
               "maxFailureWaitSeconds": 900, "maxDeltaTimeSeconds": 43200}
    # The admin console signs in at the master realm's address: make that the local admin port,
    # so the console works through the SSH tunnel while nginx blocks the master realm.
    # That changes who the admin's sign-in token says issued it, which ends the token: so it goes
    # last, after every other change.
    update_realm(token, "lens", {
        **lockout,
        "failureFactor": 10,
        "passwordPolicy": "length(10) and notUsername and notEmail",
        "loginTheme": "lens",
        "accountTheme": "lens",
        "displayName": os.environ.get("KEYCLOAK_APP_NAME") or "Lens",
    })
    update_realm(token, "master", {**lockout, "failureFactor": 5})
    update_realm(token, "master", {}, {"frontendUrl": BASE})
    print("Keycloak security settings applied.")


def main() -> None:
    command, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("", [])
    if not ((command == "security" and not args) or (command == "urls" and args)):
        sys.exit(__doc__)
    token = sign_in(*ask_login())
    try:
        security(token) if command == "security" else set_urls(token, args)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        sys.exit(f"Keycloak refused {exc.url}: HTTP {exc.code} {detail}"
                 "\nNothing after this step was changed; run the make command again.")
    except (urllib.error.URLError, TimeoutError) as exc:
        sys.exit(f"Keycloak did not answer on {BASE}: {exc}")


if __name__ == "__main__":
    main()
