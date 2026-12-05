#!/usr/bin/env python3
"""Applies Lens's Keycloak security settings through Keycloak's admin API (called by
scripts/keycloak-security.sh, which explains the settings).

Signs in to the master realm as a Keycloak admin. In a terminal it asks for the username,
password and, for an admin with two-step sign-in, the one-time code; without a terminal (the
deploy) it uses the admin login from .env, passed in by the shell script.

Environment: KC_URL (Keycloak's local admin address), APP_NAME, ENV_ADMIN_USER, ENV_ADMIN_PASSWORD.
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
                         " make keycloak-security again on the server and type the admin login when asked.")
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


def main() -> None:
    token = sign_in(*ask_login())
    lockout = {"bruteForceProtected": True, "permanentLockout": False, "waitIncrementSeconds": 60,
               "maxFailureWaitSeconds": 900, "maxDeltaTimeSeconds": 43200}
    # The admin console signs in at the master realm's address: make that the local admin port,
    # so the console works through the SSH tunnel while nginx blocks the master realm.
    update_realm(token, "master", {**lockout, "failureFactor": 5}, {"frontendUrl": BASE})
    update_realm(token, "lens", {
        **lockout,
        "failureFactor": 10,
        "passwordPolicy": "length(10) and notUsername and notEmail",
        "loginTheme": "lens",
        "displayName": os.environ.get("APP_NAME") or "Lens",
    })
    print("Keycloak security settings applied.")


if __name__ == "__main__":
    main()
