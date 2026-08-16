import hashlib
import io
import secrets
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import httpx
from cryptography import x509
from cryptography.x509.oid import NameOID
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .database import get_session
from .models import AuditEvent, EnrollmentToken, Server, ServerAgent
from .rbac import require_permissions
from .security import Principal

router = APIRouter(prefix="/api/v1", tags=["enrollment"])


class EnrollmentCreate(BaseModel):
    server_id: UUID


class EnrollmentClaim(BaseModel):
    token: str = Field(min_length=32, max_length=256)
    csr_pem: str = Field(min_length=100, max_length=20_000)
    agent_version: str = Field(min_length=1, max_length=40)


class AgentHeartbeat(BaseModel):
    version: str = Field(min_length=1, max_length=40)
    config_version: int = Field(ge=1, le=100_000)
    state: Literal["healthy", "degraded"] = "healthy"
    error: str = Field(default="", max_length=300)


class AgentRenewal(BaseModel):
    csr_pem: str = Field(min_length=100, max_length=20_000)
    agent_version: str = Field(min_length=1, max_length=40)


INSTALLER_FILES = {
    "linux": ["install-linux.sh", "renew-linux.sh", "linux.alloy",
              "domiinfra-alloy-renew.service", "domiinfra-alloy-renew.timer", "README.md"],
    "windows": ["install-windows.ps1", "renew-windows.ps1", "windows.alloy", "README.md"],
}


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalized_certificate_serial(serial: str) -> str:
    """Normalize Vault's colon-separated serial and Nginx's compact serial."""
    return serial.replace(":", "").strip().lower()


def agent_accepts_serial(agent: ServerAgent, serial: str, now: datetime | None = None) -> bool:
    presented = normalized_certificate_serial(serial)
    if secrets.compare_digest(presented, normalized_certificate_serial(agent.certificate_serial or "")):
        return True
    reference = now or datetime.now(UTC)
    return bool(agent.previous_certificate_serial and agent.previous_certificate_valid_until
                and agent.previous_certificate_valid_until > reference
                and secrets.compare_digest(presented,
                                           normalized_certificate_serial(agent.previous_certificate_serial)))


def source_ip(request: Request) -> str | None:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else None)


async def vault_token() -> str:
    settings = get_settings()
    if not settings.vault_role_id or not settings.vault_secret_id:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Vault AppRole n'est pas configuré")
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(f"{settings.vault_addr}/v1/auth/approle/login",
                                     json={"role_id": settings.vault_role_id, "secret_id": settings.vault_secret_id})
    if response.status_code != 200:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Authentification Vault impossible")
    return response.json()["auth"]["client_token"]


async def sign_agent_csr(csr_pem: str, server: Server) -> dict:
    try:
        csr = x509.load_pem_x509_csr(csr_pem.encode())
        common_names = csr.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        if not csr.is_signature_valid or len(common_names) != 1 or common_names[0].value != server.name:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "CSR invalide ou identité incorrecte") from exc
    settings = get_settings()
    token = await vault_token()
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(f"{settings.vault_addr}/v1/{settings.vault_pki_mount}/sign/domiinfra-agent",
                                     headers={"X-Vault-Token": token},
                                     json={"csr": csr_pem, "common_name": server.name, "ttl": "2160h"})
    if response.status_code != 200:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Signature du certificat refusée par Vault")
    return response.json()["data"]


async def revoke_certificate(serial: str) -> None:
    settings = get_settings()
    token = await vault_token()
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(f"{settings.vault_addr}/v1/{settings.vault_pki_mount}/revoke",
                                     headers={"X-Vault-Token": token}, json={"serial_number": serial})
    if response.status_code != 200:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Révocation du certificat refusée par Vault")


@router.get("/agents")
async def list_agents(principal: Annotated[Principal, Depends(require_permissions("agents.read"))],
                      session: Annotated[AsyncSession, Depends(get_session)]) -> list[dict]:
    rows = (await session.execute(select(Server, ServerAgent).outerjoin(ServerAgent, ServerAgent.server_id == Server.id)
                                  .order_by(Server.name))).all()
    now = datetime.now(UTC)
    return [{"server_id": str(server.id), "server": server.name, "os_family": server.os_family.capitalize(),
             "environment": server.environment, "status": "not_enrolled" if agent is None else
             ("offline" if agent.last_seen_at and now - agent.last_seen_at > timedelta(minutes=5) else agent.status),
             "version": agent.version if agent else None, "config_version": agent.config_version if agent else None,
             "last_seen_at": agent.last_seen_at if agent else None,
             "certificate_expires_at": agent.certificate_expires_at if agent else None,
             "last_error": agent.last_error if agent else None} for server, agent in rows]


@router.get("/agent-installers/{platform}")
async def download_agent_installer(platform: Literal["linux", "windows"], request: Request,
                                   principal: Annotated[Principal, Depends(require_permissions("agents.manage"))],
                                   session: Annotated[AsyncSession, Depends(get_session)]) -> StreamingResponse:
    root = Path(get_settings().agent_installer_path)
    selected = [(name, root / name) for name in INSTALLER_FILES[platform]]
    if any(not path.is_file() for _, path in selected):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Kit d'installation indisponible")
    manifest = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}\n" for name, path in selected)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, path in selected:
            bundle.writestr(name, path.read_bytes())
        bundle.writestr("SHA256SUMS", manifest)
    archive.seek(0)
    session.add(AuditEvent(event_type="agent.installer_downloaded", actor_subject=principal.subject,
                           actor_username=principal.username, resource_type="agent_installer", resource_id=platform,
                           outcome="accepted", details={"files": len(selected)}, source_ip=source_ip(request)))
    await session.commit()
    return StreamingResponse(archive, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="domiinfra-agent-{platform}.zip"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.post("/enrollments", status_code=status.HTTP_201_CREATED)
async def create_enrollment(payload: EnrollmentCreate, request: Request,
                            principal: Annotated[Principal, Depends(require_permissions("agents.manage"))],
                            session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    server = await session.get(Server, payload.server_id)
    if server is None or not server.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Serveur inconnu")
    await session.execute(EnrollmentToken.__table__.update().where(
        EnrollmentToken.server_id == server.id, EnrollmentToken.used_at.is_(None), EnrollmentToken.revoked_at.is_(None)
    ).values(revoked_at=datetime.now(UTC)))
    raw = secrets.token_urlsafe(48)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    session.add(EnrollmentToken(server_id=server.id, token_hash=token_digest(raw), created_by_subject=principal.subject,
                                expires_at=expires))
    session.add(AuditEvent(event_type="agent.enrollment_created", actor_subject=principal.subject,
                           actor_username=principal.username, resource_type="server", resource_id=str(server.id),
                           outcome="accepted", details={"expires_at": expires.isoformat()}, source_ip=source_ip(request)))
    await session.commit()
    return {"token": raw, "expires_at": expires, "server": server.name, "os_family": server.os_family.capitalize(),
            "environment": server.environment,
            "claim_url": f"{get_settings().public_url}/api/v1/enrollments/claim"}


@router.post("/enrollments/claim")
async def claim_enrollment(payload: EnrollmentClaim, request: Request,
                           session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    enrollment = await session.scalar(select(EnrollmentToken).where(
        EnrollmentToken.token_hash == token_digest(payload.token)).with_for_update())
    now = datetime.now(UTC)
    if enrollment is None or enrollment.used_at or enrollment.revoked_at or enrollment.expires_at <= now:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Jeton invalide, expiré ou déjà utilisé")
    server = await session.get(Server, enrollment.server_id)
    certificate = await sign_agent_csr(payload.csr_pem, server)
    agent = await session.scalar(select(ServerAgent).where(ServerAgent.server_id == server.id).with_for_update())
    if agent is None:
        agent = ServerAgent(server_id=server.id)
        session.add(agent)
    elif agent.certificate_serial:
        await revoke_certificate(agent.certificate_serial)
    enrollment.used_at = now
    agent.status, agent.version, agent.enrolled_at, agent.last_seen_at = "online", payload.agent_version, now, now
    agent.certificate_serial = certificate["serial_number"]
    agent.previous_certificate_serial = None
    agent.previous_certificate_valid_until = None
    agent.certificate_expires_at = datetime.fromtimestamp(certificate["expiration"], UTC)
    session.add(AuditEvent(event_type="agent.enrolled", actor_subject=f"enrollment:{enrollment.id}",
                           actor_username=server.name, resource_type="server_agent", resource_id=str(agent.id),
                           outcome="accepted", details={"serial": agent.certificate_serial}, source_ip=source_ip(request)))
    await session.commit()
    return {"server_id": str(server.id), "server": server.name, "environment": server.environment,
            "certificate": certificate["certificate"], "ca_chain": certificate.get("ca_chain", []),
            "serial_number": certificate["serial_number"], "loki_push_url": f"{get_settings().public_url}/loki/api/v1/push",
            "config_version": agent.config_version}


@router.delete("/agents/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_agent(server_id: UUID, request: Request,
                       principal: Annotated[Principal, Depends(require_permissions("agents.manage"))],
                       session: Annotated[AsyncSession, Depends(get_session)]) -> None:
    agent = await session.scalar(select(ServerAgent).where(ServerAgent.server_id == server_id).with_for_update())
    if agent is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent inconnu")
    if agent.certificate_serial:
        await revoke_certificate(agent.certificate_serial)
    if agent.previous_certificate_serial:
        await revoke_certificate(agent.previous_certificate_serial)
    agent.status, agent.certificate_serial, agent.certificate_expires_at = "revoked", None, None
    agent.previous_certificate_serial, agent.previous_certificate_valid_until = None, None
    session.add(AuditEvent(event_type="agent.revoked", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="server_agent", resource_id=str(agent.id), outcome="accepted",
                           details={}, source_ip=source_ip(request)))
    await session.commit()


@router.post("/agents/{server_id}/renew")
async def renew_agent_certificate(server_id: UUID, payload: AgentRenewal, request: Request,
                                  session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    """Rotate an agent certificate using its still-valid mTLS identity."""
    serial = normalized_certificate_serial(request.headers.get("x-ssl-client-serial", ""))
    verified = request.headers.get("x-ssl-client-verify", "")
    row = await session.execute(
        select(ServerAgent, Server)
        .join(Server, Server.id == ServerAgent.server_id)
        .where(ServerAgent.server_id == server_id)
        .with_for_update()
    )
    result = row.first()
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent inconnu")
    agent, server = result
    presented_is_current = secrets.compare_digest(
        serial, normalized_certificate_serial(agent.certificate_serial or ""))
    if (verified != "SUCCESS" or request.headers.get("x-ssl-client-cn", "") != server.name
            or agent.status == "revoked" or not agent_accepts_serial(agent, serial)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Certificat agent invalide")
    certificate = await sign_agent_csr(payload.csr_pem, server)
    now = datetime.now(UTC)
    if presented_is_current:
        agent.previous_certificate_serial = agent.certificate_serial
        agent.previous_certificate_valid_until = now + timedelta(hours=24)
    agent.status = "online"
    agent.version = payload.agent_version
    agent.certificate_serial = certificate["serial_number"]
    agent.certificate_expires_at = datetime.fromtimestamp(certificate["expiration"], UTC)
    agent.last_seen_at = now
    agent.last_error = None
    session.add(AuditEvent(event_type="agent.certificate_renewed", actor_subject=f"agent:{agent.id}",
                           actor_username=server.name, resource_type="server_agent", resource_id=str(agent.id),
                           outcome="accepted", details={"serial": agent.certificate_serial},
                           source_ip=source_ip(request)))
    await session.commit()
    return {"certificate": certificate["certificate"], "ca_chain": certificate.get("ca_chain", []),
            "serial_number": certificate["serial_number"], "expires_at": agent.certificate_expires_at}


@router.post("/agents/{server_id}/heartbeat", status_code=status.HTTP_204_NO_CONTENT)
async def agent_heartbeat(server_id: UUID, payload: AgentHeartbeat, request: Request,
                          session: Annotated[AsyncSession, Depends(get_session)]) -> None:
    serial = request.headers.get("x-ssl-client-serial", "")
    verified = request.headers.get("x-ssl-client-verify", "")
    agent = await session.scalar(select(ServerAgent).where(ServerAgent.server_id == server_id).with_for_update())
    if agent is None or verified != "SUCCESS" or not agent_accepts_serial(agent, serial):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Certificat agent invalide")
    agent.status = "online" if payload.state == "healthy" else "degraded"
    agent.version, agent.config_version, agent.last_seen_at = payload.version, payload.config_version, datetime.now(UTC)
    agent.last_error = payload.error or None
    await session.commit()


@router.get("/agents/ingestion-heartbeat", status_code=status.HTTP_204_NO_CONTENT)
async def ingestion_heartbeat(request: Request,
                              session: Annotated[AsyncSession, Depends(get_session)]) -> None:
    """Internal Nginx auth subrequest: validates identity and records actual ingestion."""
    serial = request.headers.get("x-ssl-client-serial", "")
    server_name = request.headers.get("x-ssl-client-cn", "")
    verified = request.headers.get("x-ssl-client-verify", "")
    internal_secret = get_settings().ingestion_internal_secret
    supplied_secret = request.headers.get("x-domiinfra-internal-auth", "")
    if not internal_secret or not secrets.compare_digest(internal_secret, supplied_secret):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Canal d'ingestion non autorisé")
    row = await session.execute(select(ServerAgent, Server).join(Server, Server.id == ServerAgent.server_id)
                                .where(Server.name == server_name).with_for_update())
    result = row.first()
    if result is None or verified != "SUCCESS" or not agent_accepts_serial(result[0], serial):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Identité d'ingestion invalide")
    agent, _ = result
    agent.status, agent.last_seen_at = "online", datetime.now(UTC)
    await session.commit()
