from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .database import get_session
from .models import AuditEvent, RolePolicy
from .security import Principal, current_principal

router = APIRouter(prefix="/api/v1/admin", tags=["administration"])

ROLES = ("admin", "operator", "developer")
PERMISSIONS = {
    "dashboard.read": ("Pilotage", "Consulter le tableau de bord"),
    "inventory.read": ("Serveurs", "Consulter l’inventaire"),
    "inventory.manage": ("Serveurs", "Ajouter, modifier et supprimer des serveurs"),
    "logs.read": ("Journaux", "Consulter les journaux approuvés"),
    "diagnostics.execute": ("Actions", "Exécuter les diagnostics en lecture seule"),
    "actions.execute": ("Actions", "Exécuter les opérations approuvées"),
    "actions.approve": ("Actions", "Approuver les opérations sensibles"),
    "alerts.read": ("Supervision", "Consulter les alertes"),
    "alerts.acknowledge": ("Supervision", "Acquitter les alertes"),
    "agents.read": ("Agents", "Consulter l’état des agents"),
    "agents.manage": ("Agents", "Enrôler, renouveler et révoquer des agents"),
    "audit.read": ("Gouvernance", "Consulter le journal d’audit"),
    "administration.read": ("Gouvernance", "Consulter les rôles et permissions"),
    "administration.manage": ("Gouvernance", "Modifier les rôles et permissions"),
}

DEFAULT_ROLE_PERMISSIONS = {
    "admin": list(PERMISSIONS),
    "operator": ["dashboard.read", "inventory.read", "logs.read", "diagnostics.execute", "actions.execute",
                 "alerts.read", "alerts.acknowledge", "agents.read"],
    "developer": ["dashboard.read", "inventory.read", "logs.read", "diagnostics.execute", "alerts.read"],
}


class RolePolicyUpdate(BaseModel):
    permissions: list[str]


async def permissions_for(session: AsyncSession, principal: Principal) -> frozenset[str]:
    roles = principal.roles.intersection(ROLES)
    stored = {row.role: row.permissions for row in (await session.scalars(
        select(RolePolicy).where(RolePolicy.role.in_(roles)))).all()}
    granted: set[str] = set()
    for role in roles:
        granted.update(stored.get(role, DEFAULT_ROLE_PERMISSIONS.get(role, [])))
    return frozenset(granted)


def require_permissions(*required: str):
    async def dependency(principal: Annotated[Principal, Depends(current_principal)],
                         session: Annotated[AsyncSession, Depends(get_session)]) -> Principal:
        granted = await permissions_for(session, principal)
        if not granted.intersection(required):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Permission insuffisante")
        return principal
    return dependency


@router.get("/roles")
async def list_role_policies(
    principal: Annotated[Principal, Depends(require_permissions("administration.read", "administration.manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    stored = {row.role: row for row in (await session.scalars(select(RolePolicy))).all()}
    return {
        "permissions": [{"id": key, "category": value[0], "label": value[1]} for key, value in PERMISSIONS.items()],
        "roles": [{"id": role, "permissions": sorted((stored[role].permissions if role in stored else DEFAULT_ROLE_PERMISSIONS[role])),
                   "updated_at": stored[role].updated_at if role in stored else None,
                   "updated_by": stored[role].updated_by_username if role in stored else None} for role in ROLES],
        "assignment_source": "Microsoft Entra ID",
    }


@router.put("/roles/{role}")
async def update_role_policy(
    role: str,
    payload: RolePolicyUpdate,
    request: Request,
    principal: Annotated[Principal, Depends(require_permissions("administration.manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    if role not in ROLES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rôle inconnu")
    requested = set(payload.permissions)
    unknown = requested.difference(PERMISSIONS)
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Permissions inconnues : {', '.join(sorted(unknown))}")
    if role == "admin":
        requested.add("administration.manage")
    elif "administration.manage" in requested:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "La gestion des droits est réservée au rôle Admin")
    policy = await session.get(RolePolicy, role, with_for_update=True)
    before = sorted(policy.permissions if policy else DEFAULT_ROLE_PERMISSIONS[role])
    now = datetime.now(UTC)
    if policy is None:
        policy = RolePolicy(role=role)
        session.add(policy)
    policy.permissions = sorted(requested)
    policy.updated_at = now
    policy.updated_by_subject = principal.subject
    policy.updated_by_username = principal.username
    session.add(AuditEvent(event_type="rbac.policy_updated", actor_subject=principal.subject,
                           actor_username=principal.username, resource_type="role_policy", resource_id=role,
                           outcome="accepted", details={"before": before, "after": policy.permissions},
                           source_ip=request.headers.get("x-real-ip") or (request.client.host if request.client else None)))
    await session.commit()
    return {"id": role, "permissions": policy.permissions, "updated_at": now, "updated_by": principal.username}
