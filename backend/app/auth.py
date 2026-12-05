"""Keycloak access-token validation and role checks."""

import logging
from dataclasses import dataclass, field
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings

bearer = HTTPBearer(auto_error=False)
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class User:
    sub: str
    name: str
    roles: frozenset[str] = field(default_factory=frozenset)

    def has(self, role: str) -> bool:
        return role in self.roles


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(settings.keycloak_jwks_url, cache_keys=True, lifespan=3600)


def decode_token(token: str) -> dict:
    key = _jwks_client().get_signing_key_from_jwt(token).key
    claims = jwt.decode(
        token,
        key,
        algorithms=["RS256"],
        issuer=settings.keycloak_issuer,
        # Keycloak's default audience is "account"; we check the client (azp) instead.
        options={"verify_aud": False, "require": ["exp", "iss", "sub"]},
    )
    if claims.get("azp") not in settings.allowed_clients:
        raise jwt.InvalidTokenError("token issued to an unknown client")
    return claims


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    try:
        claims = decode_token(creds.credentials)
    except jwt.PyJWTError as exc:
        # The reason goes to the log only, not to the caller.
        log.info("rejected token: %s", exc)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in") from exc
    name = claims.get("name") or claims.get("preferred_username") or "Member"
    roles = frozenset(claims.get("realm_access", {}).get("roles", []))
    return User(sub=claims["sub"], name=name, roles=roles)


def require(role: str):
    """Dependency factory: `user: User = Depends(require("member"))`."""

    def check(user: User = Depends(current_user)) -> User:
        # Admins can do everything members can.
        if user.has(role) or (role == "member" and user.has("admin")):
            return user
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role '{role}'")

    return check
