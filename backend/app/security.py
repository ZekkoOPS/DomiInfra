from dataclasses import dataclass
from typing import Annotated

import httpx
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import Settings, get_settings

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    subject: str
    username: str
    roles: frozenset[str]


async def current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentification requise")
    try:
        key = jwt.PyJWKClient(settings.oidc_jwks_url).get_signing_key_from_jwt(credentials.credentials)
        # Entra peut encore émettre un access token v1 pour une ressource dont
        # requestedAccessTokenVersion n'a pas été fixé à 2. Les deux formats
        # restent strictement bornés au tenant et à l'API DomiInfra attendus.
        issuers: str | list[str] = settings.oidc_issuer
        audiences: str | list[str] = settings.oidc_audience
        if settings.oidc_tenant_id:
            issuers = [settings.oidc_issuer, f"https://sts.windows.net/{settings.oidc_tenant_id}/"]
            audiences = [settings.oidc_audience, f"api://{settings.oidc_audience}"]
        claims = jwt.decode(credentials.credentials, key.key, algorithms=["RS256"], audience=audiences, issuer=issuers)
    except (httpx.HTTPError, KeyError, jwt.PyJWTError) as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Jeton invalide") from exc
    if settings.oidc_tenant_id and claims.get("tid") != settings.oidc_tenant_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Tenant non autorisé")
    authorized_client = claims.get("azp") or claims.get("appid")
    if settings.oidc_authorized_client_id and authorized_client != settings.oidc_authorized_client_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Application cliente non autorisée")
    raw_roles = [*claims.get("realm_access", {}).get("roles", []), *claims.get("roles", [])]
    role_map = {"DomiInfra.Admin": "admin", "DomiInfra.Operator": "operator", "DomiInfra.Developer": "developer"}
    roles = frozenset(role_map.get(role, role) for role in raw_roles)
    subject = claims.get("oid") or claims["sub"]
    username = claims.get("preferred_username") or claims.get("upn") or claims.get("name") or subject
    return Principal(subject, username, roles)


def require_roles(*allowed: str):
    async def dependency(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if not principal.roles.intersection(allowed):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Action non autorisée")
        return principal
    return dependency
