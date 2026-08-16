from datetime import UTC, datetime, timedelta
from dataclasses import asdict
import json
from pathlib import Path
import re
from ipaddress import ip_address
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
import httpx
import redis.asyncio as redis

from .catalog import Catalog, catalog_fingerprints, get_catalog
from .catalog_signature import verify_catalog
from .config import get_settings
from .database import get_session
from .enrollment import router as enrollment_router
from .monitoring import router as monitoring_router
from .rbac import permissions_for, require_permissions, router as rbac_router
from .models import ActionJob, ActionJobTarget, AuditEvent, Server
from .security import Principal, current_principal
from .tasks import execute_job
from .zabbix import ZabbixUnavailable, host_states as zabbix_host_states, match_host as match_zabbix_host, version as zabbix_version

app = FastAPI(title="DomiInfra API", version="0.2.0", docs_url=None, redoc_url=None)
app.include_router(enrollment_router)
app.include_router(monitoring_router)
app.include_router(rbac_router)


class ActionRequest(BaseModel):
    action_id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,99}$")
    target_ids: list[UUID] = Field(min_length=1, max_length=20)
    environment: Literal["development", "staging", "production"]
    parameters: dict[str, str] = Field(default_factory=dict)
    reason: str = Field(min_length=10, max_length=500)


class JobResponse(BaseModel):
    id: UUID
    action_id: str
    state: str
    created_at: datetime
    requested_by: str


class JobDetail(JobResponse):
    result_summary: dict | None = None
    targets: list[dict]


class ServerCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]+$")
    hostname: str = Field(min_length=2, max_length=255, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]+$")
    ip_address: str
    operating_system: str = Field(min_length=2, max_length=120)
    os_family: Literal["Linux", "Windows"]
    role: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    environment: Literal["development", "staging", "production"]
    transport: Literal["ssh", "winrm"]
    connection_port: int = Field(ge=1, le=65535)
    credential_ref: str = Field(pattern=r"^secret/data/domiinfra/hosts/[a-zA-Z0-9._-]+$", max_length=255)
    allowed_services: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("ip_address")
    @classmethod
    def valid_ip(cls, value: str) -> str:
        return str(ip_address(value))

    @field_validator("transport")
    @classmethod
    def valid_transport(cls, value: str, info) -> str:
        family = info.data.get("os_family")
        if (family == "Windows" and value != "winrm") or (family == "Linux" and value != "ssh"):
            raise ValueError("Le transport ne correspond pas au système")
        return value

    @field_validator("allowed_services")
    @classmethod
    def valid_allowed_services(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for raw in values:
            value = raw.strip()
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}", value):
                raise ValueError(f"Nom technique de service invalide : {raw}")
            if value not in normalized:
                normalized.append(value)
        return normalized


class ServerUpdate(ServerCreate):
    enabled: bool = True


class LogReadRequest(BaseModel):
    server_id: UUID
    source: Literal["application"]
    lines: Literal[50, 100, 200, 500] = 100


class LokiSessionRequest(BaseModel):
    server_id: UUID
    source: Literal["application"] = "application"
    start: datetime
    end: datetime | None = None
    level: Literal["ALL", "INFO", "WARNING", "ERROR"] = "ALL"
    search: str = Field(default="", max_length=100)
    limit: int = Field(default=500, ge=1, le=2000)


class ApprovalDecision(BaseModel):
    comment: str = Field(min_length=5, max_length=500)


def serialize_server(server: Server) -> dict:
    return {"id": str(server.id), "name": server.name, "hostname": server.hostname, "ip": server.ip_address,
            "os": server.operating_system, "os_family": server.os_family, "role": server.role, "description": server.description,
            "environment": server.environment, "transport": server.transport, "port": server.connection_port,
            "credential_ref": server.credential_ref, "allowed_services": server.allowed_services, "status": server.status,
            "cpu": server.cpu_percent, "ram": server.memory_percent, "disk": server.disk_percent, "enabled": server.enabled,
            "last_seen_at": server.last_seen_at}


def client_ip(request: Request) -> str | None:
    # Nginx overwrites X-Forwarded-For; only the right-most trusted hop is used by the deployment.
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else None)


def job_response(job: ActionJob) -> JobResponse:
    return JobResponse(id=job.id, action_id=job.action_id, state=job.state, created_at=job.created_at, requested_by=job.requested_by_username)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/system/status", tags=["system"])
async def system_status(
    principal: Annotated[Principal, Depends(require_permissions("administration.read"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    settings = get_settings()
    components: list[dict] = []

    async def check_http(name: str, url: str, accepted: set[int] = {200}) -> None:
        started = datetime.now(UTC)
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                response = await client.get(url)
            state = "operational" if response.status_code in accepted else "unavailable"
            detail = f"HTTP {response.status_code}"
            if name == "Vault":
                payload = response.json()
                if not payload.get("initialized", True):
                    detail = "Vault non initialisé"
                elif payload.get("sealed", False):
                    detail = "Vault scellé — déverrouillage requis"
                elif state == "operational":
                    detail = f"Vault {payload.get('version', '')} déverrouillé".strip()
        except Exception as exc:
            state, detail = "unavailable", type(exc).__name__
        latency = round((datetime.now(UTC) - started).total_seconds() * 1000)
        components.append({"id": name.lower(), "name": name, "state": state, "latency_ms": latency, "detail": detail})

    started = datetime.now(UTC)
    try:
        await session.execute(text("SELECT 1"))
        components.append({"id": "postgresql", "name": "PostgreSQL", "state": "operational",
                           "latency_ms": round((datetime.now(UTC) - started).total_seconds() * 1000), "detail": "Connexion validée"})
    except Exception as exc:
        components.append({"id": "postgresql", "name": "PostgreSQL", "state": "unavailable",
                           "latency_ms": None, "detail": type(exc).__name__})

    started = datetime.now(UTC)
    redis_client = redis.from_url(settings.redis_url)
    try:
        await redis_client.ping()
        components.append({"id": "redis", "name": "Redis", "state": "operational",
                           "latency_ms": round((datetime.now(UTC) - started).total_seconds() * 1000), "detail": "File disponible"})
    except Exception as exc:
        components.append({"id": "redis", "name": "Redis", "state": "unavailable", "latency_ms": None, "detail": type(exc).__name__})
    finally:
        await redis_client.aclose()

    await check_http("Vault", f"{settings.vault_addr}/v1/sys/health?standbyok=true&sealedcode=503&uninitcode=503")
    await check_http("Loki", f"{settings.loki_url}/ready")
    signature = verify_catalog(Path(settings.action_catalog_path), Path(settings.automation_root),
                               Path(settings.catalog_public_key_path), Path(settings.catalog_signature_path))
    components.append({"id": "catalog", "name": "Catalogue signé", "state": "operational" if signature.valid else "unavailable",
                       "latency_ms": None, "detail": signature.signer if signature.valid else signature.error})
    overall = "operational" if all(item["state"] == "operational" for item in components) else "degraded"
    return {"status": overall, "environment": settings.environment, "execution_enabled": settings.execution_enabled,
            "checked_at": datetime.now(UTC), "components": components}


@app.get("/api/v1/me", tags=["identity"])
async def me(request: Request, principal: Annotated[Principal, Depends(current_principal)],
             session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    permissions = sorted(await permissions_for(session, principal))
    recent_login = await session.scalar(select(AuditEvent.id).where(
        AuditEvent.event_type == "auth.login", AuditEvent.actor_subject == principal.subject,
        AuditEvent.created_at >= datetime.now(UTC) - timedelta(minutes=30)).limit(1))
    if recent_login is None:
        session.add(AuditEvent(event_type="auth.login", actor_subject=principal.subject,
                               actor_username=principal.username, resource_type="session",
                               resource_id=principal.subject, outcome="accepted",
                               details={"roles": sorted(principal.roles)}, source_ip=client_ip(request)))
        await session.commit()
    return {"id": principal.subject, "username": principal.username, "roles": sorted(principal.roles),
            "permissions": permissions}


@app.get("/api/v1/servers", tags=["inventory"])
async def list_servers(
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[AsyncSession, Depends(get_session)],
    environment: str | None = Query(None, pattern="^(development|staging|production)$"),
) -> list[dict]:
    query = select(Server).order_by(Server.environment, Server.name)
    if environment:
        query = query.where(Server.environment == environment)
    return [serialize_server(server) for server in (await session.scalars(query)).all()]


@app.post("/api/v1/servers", status_code=status.HTTP_201_CREATED, tags=["inventory"])
async def create_server(
    payload: ServerCreate,
    request: Request,
    principal: Annotated[Principal, Depends(require_permissions("inventory.manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    server = Server(name=payload.name, hostname=payload.hostname, ip_address=payload.ip_address,
                    operating_system=payload.operating_system, os_family=payload.os_family, role=payload.role,
                    description=payload.description, environment=payload.environment, transport=payload.transport,
                    connection_port=payload.connection_port, credential_ref=payload.credential_ref,
                    allowed_services=sorted(set(payload.allowed_services)), status="unknown")
    session.add(server)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Ce nom ou cet hôte existe déjà") from exc
    session.add(AuditEvent(event_type="server.created", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="server", resource_id=str(server.id), outcome="accepted",
                           details={"name": server.name, "environment": server.environment, "transport": server.transport}, source_ip=client_ip(request)))
    await session.commit()
    return serialize_server(server)


@app.put("/api/v1/servers/{server_id}", tags=["inventory"])
async def update_server(server_id: UUID, payload: ServerUpdate, request: Request,
                        principal: Annotated[Principal, Depends(require_permissions("inventory.manage"))],
                        session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    server = await session.get(Server, server_id, with_for_update=True)
    if server is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Serveur inconnu")
    before = {"name": server.name, "hostname": server.hostname, "environment": server.environment,
              "enabled": server.enabled, "allowed_services": list(server.allowed_services)}
    for field, value in payload.model_dump().items():
        setattr(server, field, sorted(set(value)) if field == "allowed_services" else value)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Ce nom ou cet hôte existe déjà") from exc
    session.add(AuditEvent(event_type="server.updated", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="server", resource_id=str(server.id), outcome="accepted",
                           details={"before": before, "after": {"name": server.name, "hostname": server.hostname,
                           "environment": server.environment, "enabled": server.enabled,
                           "allowed_services": server.allowed_services}}, source_ip=client_ip(request)))
    await session.commit()
    return serialize_server(server)


@app.delete("/api/v1/servers/{server_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["inventory"])
async def delete_server(server_id: UUID, request: Request,
                        principal: Annotated[Principal, Depends(require_permissions("inventory.manage"))],
                        session: Annotated[AsyncSession, Depends(get_session)]) -> None:
    server = await session.get(Server, server_id, with_for_update=True)
    if server is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Serveur inconnu")
    linked = await session.scalar(select(func.count()).select_from(ActionJobTarget).where(ActionJobTarget.server_id == server_id))
    if linked:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ce serveur possède un historique d’exécution et ne peut pas être supprimé")
    session.add(AuditEvent(event_type="server.deleted", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="server", resource_id=str(server.id), outcome="accepted",
                           details={"name": server.name, "hostname": server.hostname}, source_ip=client_ip(request)))
    await session.delete(server)
    await session.commit()


@app.get("/api/v1/dashboard", tags=["dashboard"])
async def dashboard(
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[AsyncSession, Depends(get_session)],
    environment: str = Query("production", pattern="^(development|staging|production)$"),
) -> dict:
    servers = list((await session.scalars(select(Server).where(Server.environment == environment, Server.enabled.is_(True)).order_by(Server.name))).all())
    active_jobs = await session.scalar(select(func.count()).select_from(ActionJob).where(ActionJob.state.in_(["queued", "running", "pending_approval"])))
    zabbix_states = None
    zabbix_error = None
    try:
        zabbix_states = await zabbix_host_states()
    except ZabbixUnavailable as exc:
        zabbix_error = str(exc)

    enriched = []
    for server in servers:
        zabbix = match_zabbix_host(zabbix_states or {}, server.hostname, server.name)
        enriched.append({
            "id": str(server.id), "name": server.name, "hostname": server.hostname,
            "os": server.operating_system, "role": server.role, "ip": server.ip_address,
            "allowed_services": server.allowed_services,
            "status": zabbix.status if zabbix else server.status,
            "cpu": zabbix.cpu_percent if zabbix and zabbix.cpu_percent is not None else server.cpu_percent,
            "ram": zabbix.memory_percent if zabbix and zabbix.memory_percent is not None else server.memory_percent,
            "disk": zabbix.disk_percent if zabbix and zabbix.disk_percent is not None else server.disk_percent,
            "monitoring_source": "zabbix" if zabbix else "domiinfra",
            "zabbix": None if not zabbix else {"host_id": zabbix.host_id, "problems": zabbix.problems,
                                                "highest_severity": zabbix.highest_severity, "available": zabbix.available},
        })
    return {
        "summary": {
            "servers": len(servers),
            "healthy": sum(server["status"] == "healthy" for server in enriched),
            "warnings": sum(server["status"] == "warning" for server in enriched),
            "critical": sum(server["status"] == "critical" for server in enriched),
            "active_jobs": active_jobs or 0,
        },
        "servers": enriched,
        "monitoring": {"provider": "zabbix", "connected": zabbix_states is not None, "error": zabbix_error},
        "viewer": {"username": principal.username, "roles": sorted(principal.roles)},
    }


@app.get("/api/v1/integrations/zabbix/status", tags=["integrations"])
async def zabbix_status(
    principal: Annotated[Principal, Depends(require_permissions("administration.read"))],
) -> dict:
    try:
        detected_version = await zabbix_version()
        states = await zabbix_host_states()
        return {"configured": True, "connected": True, "version": detected_version,
                "monitored_hosts": len({state.host_id for state in states.values()}), "error": None}
    except ZabbixUnavailable as exc:
        return {"configured": bool(get_settings().zabbix_url), "connected": False, "version": None,
                "monitored_hosts": 0, "error": str(exc)}


@app.get("/api/v1/catalog", tags=["actions"])
async def catalog(principal: Annotated[Principal, Depends(current_principal)], catalog_data: Annotated[Catalog, Depends(get_catalog)]) -> dict:
    settings = get_settings()
    signature = verify_catalog(Path(settings.action_catalog_path), Path(settings.automation_root),
                               Path(settings.catalog_public_key_path), Path(settings.catalog_signature_path))
    if not signature.valid:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"Catalogue non signé ou altéré : {signature.error}")
    allowed = [action for action in catalog_data.actions if principal.roles.intersection(action.permissions)]
    return {"version": catalog_data.version, "signature": asdict(signature),
            "actions": [action.model_dump() for action in allowed]}


@app.post("/api/v1/actions/execute", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED, tags=["actions"])
async def execute_action(
    payload: ActionRequest,
    request: Request,
    principal: Annotated[Principal, Depends(require_permissions("diagnostics.execute", "actions.execute"))],
    session: Annotated[AsyncSession, Depends(get_session)],
    catalog_data: Annotated[Catalog, Depends(get_catalog)],
) -> JobResponse:
    try:
        action = catalog_data.action(payload.action_id)
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Action inconnue") from exc
    granted = await permissions_for(session, principal)
    needed_permission = "diagnostics.execute" if action.id == "disk_usage_check" else "actions.execute"
    if needed_permission not in granted or not principal.roles.intersection(action.permissions):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Action non autorisée")
    targets = list((await session.scalars(select(Server).where(Server.id.in_(payload.target_ids), Server.enabled.is_(True)))).all())
    if len(targets) != len(set(payload.target_ids)) or any(target.environment != payload.environment for target in targets):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cible invalide ou hors environnement")
    try:
        allowed_services = set.intersection(*(set(target.allowed_services) for target in targets)) if targets else set()
        parameters = action.validate_parameters(payload.parameters, allowed_services)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    needs_approval = payload.environment == "production" and action.approval.production
    try:
        catalog_sha256, playbook_sha256 = catalog_fingerprints(action)
    except (OSError, ValueError) as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Catalogue d'exécution indisponible") from exc
    job = ActionJob(action_id=action.id, action_version=catalog_data.version,
                    catalog_sha256=catalog_sha256, playbook_sha256=playbook_sha256, environment=payload.environment,
                    state="pending_approval" if needs_approval else "queued", parameters=parameters, reason=payload.reason,
                    requested_by_subject=principal.subject, requested_by_username=principal.username,
                    queued_at=None if needs_approval else datetime.now(UTC))
    session.add(job)
    await session.flush()
    session.add_all(ActionJobTarget(job_id=job.id, server_id=target.id) for target in targets)
    session.add(AuditEvent(event_type="action.requested", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="action_job", resource_id=str(job.id), outcome="accepted",
                           details={"action_id": action.id, "target_count": len(targets), "approval_required": needs_approval}, source_ip=client_ip(request)))
    await session.commit()
    if not needs_approval:
        execute_job.delay(str(job.id))
    return job_response(job)


@app.post("/api/v1/logs/read", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED, tags=["logs"])
async def read_logs(payload: LogReadRequest, request: Request,
                    principal: Annotated[Principal, Depends(require_permissions("logs.read"))],
                    session: Annotated[AsyncSession, Depends(get_session)]) -> JobResponse:
    raise HTTPException(status.HTTP_410_GONE, "Cette lecture a été remplacée par les sessions Loki sans stockage en base")


@app.post("/api/v1/logs/sessions", status_code=status.HTTP_201_CREATED, tags=["logs"])
async def create_log_session(payload: LokiSessionRequest, request: Request,
                             principal: Annotated[Principal, Depends(require_permissions("logs.read"))],
                             session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    server = await session.get(Server, payload.server_id)
    if server is None or not server.enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cible de journal invalide")
    end = payload.end or datetime.now(UTC)
    start = payload.start.astimezone(UTC)
    end = end.astimezone(UTC)
    if start >= end or (end - start).total_seconds() > 48 * 3600:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Période invalide ou supérieure à 48 heures")
    session_id = str(uuid4())
    data = {"subject": principal.subject, "server": server.name, "source": payload.source,
            "start": start.isoformat(), "end": end.isoformat(), "follow": payload.end is None, "level": payload.level,
            "search": payload.search, "limit": payload.limit}
    cache = redis.from_url(get_settings().redis_url, decode_responses=True)
    await cache.setex(f"domiinfra:log-session:{session_id}", 900, json.dumps(data))
    await cache.aclose()
    session.add(AuditEvent(event_type="logs.session_started", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="server", resource_id=str(server.id), outcome="accepted",
                           details={"source": payload.source, "start": start.isoformat(), "end": end.isoformat(),
                                    "level": payload.level, "limit": payload.limit}, source_ip=client_ip(request)))
    await session.commit()
    return {"id": session_id, "expires_in": 900}


@app.get("/api/v1/logs/sessions/{session_id}", tags=["logs"])
async def query_log_session(session_id: UUID,
                            principal: Annotated[Principal, Depends(require_permissions("logs.read"))]) -> dict:
    cache = redis.from_url(get_settings().redis_url, decode_responses=True)
    raw = await cache.get(f"domiinfra:log-session:{session_id}")
    await cache.aclose()
    if raw is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session de journaux expirée")
    data = json.loads(raw)
    if data["subject"] != principal.subject and "admin" not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Session non autorisée")
    labels = f'server={json.dumps(data["server"])},source={json.dumps(data["source"])}'
    if data["level"] != "ALL":
        labels += f',level={json.dumps(data["level"])}'
    selector = "{" + labels + "}"
    if data["search"]:
        selector += f' |= {json.dumps(data["search"])}'
    params = {"query": selector, "start": data["start"],
              "end": datetime.now(UTC).isoformat() if data.get("follow") else data["end"],
              "limit": data["limit"], "direction": "forward"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{get_settings().loki_url}/loki/api/v1/query_range", params=params,
                                        headers={"X-Scope-OrgID": data["server"]})
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Loki est temporairement indisponible") from exc
    entries = []
    for stream in response.json().get("data", {}).get("result", []):
        for timestamp, line in stream.get("values", []):
            entries.append({"timestamp": timestamp, "line": line, "labels": stream.get("stream", {})})
    entries.sort(key=lambda item: item["timestamp"])
    return {"entries": entries, "session_id": str(session_id)}


@app.post("/api/v1/actions/{job_id}/approve", response_model=JobResponse, tags=["actions"])
async def approve_action(
    job_id: UUID,
    payload: ApprovalDecision,
    request: Request,
    principal: Annotated[Principal, Depends(require_permissions("actions.approve"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobResponse:
    job = await session.get(ActionJob, job_id, with_for_update=True)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exécution inconnue")
    if job.state != "pending_approval":
        raise HTTPException(status.HTTP_409_CONFLICT, "Cette exécution ne peut plus être approuvée")
    if job.requested_by_subject == principal.subject:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Le demandeur ne peut pas approuver sa propre action")
    job.state, job.approved_by_subject, job.approved_at, job.queued_at = "queued", principal.subject, datetime.now(UTC), datetime.now(UTC)
    session.add(AuditEvent(event_type="action.approved", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="action_job", resource_id=str(job.id), outcome="accepted",
                           details={"comment": payload.comment}, source_ip=client_ip(request)))
    await session.commit()
    execute_job.delay(str(job.id))
    return job_response(job)


@app.post("/api/v1/actions/{job_id}/reject", response_model=JobResponse, tags=["actions"])
async def reject_action(
    job_id: UUID,
    payload: ApprovalDecision,
    request: Request,
    principal: Annotated[Principal, Depends(require_permissions("actions.approve"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobResponse:
    job = await session.get(ActionJob, job_id, with_for_update=True)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exécution inconnue")
    if job.state != "pending_approval":
        raise HTTPException(status.HTTP_409_CONFLICT, "Cette exécution a déjà été traitée")
    if job.requested_by_subject == principal.subject:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Le demandeur ne peut pas traiter sa propre action")
    job.state, job.finished_at = "rejected", datetime.now(UTC)
    job.result_summary = {"rejected": True, "comment": payload.comment}
    session.add(AuditEvent(event_type="action.rejected", actor_subject=principal.subject, actor_username=principal.username,
                           resource_type="action_job", resource_id=str(job.id), outcome="rejected",
                           details={"comment": payload.comment, "requested_by": job.requested_by_username},
                           source_ip=client_ip(request)))
    await session.commit()
    return job_response(job)


@app.get("/api/v1/actions/approvals/pending", tags=["actions"])
async def pending_approvals(
    principal: Annotated[Principal, Depends(require_permissions("actions.approve"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict]:
    jobs = list((await session.scalars(select(ActionJob).where(ActionJob.state == "pending_approval")
                                       .order_by(ActionJob.created_at))).all())
    if not jobs:
        return []
    rows = (await session.execute(select(ActionJobTarget.job_id, Server.name)
                                  .join(Server, Server.id == ActionJobTarget.server_id)
                                  .where(ActionJobTarget.job_id.in_([job.id for job in jobs])))).all()
    targets: dict[UUID, list[str]] = {}
    for job_id, server_name in rows:
        targets.setdefault(job_id, []).append(server_name)
    return [{"id": str(job.id), "action_id": job.action_id, "environment": job.environment,
             "parameters": job.parameters, "reason": job.reason, "requested_by": job.requested_by_username,
             "requested_by_subject": job.requested_by_subject, "created_at": job.created_at,
             "targets": targets.get(job.id, []), "can_decide": job.requested_by_subject != principal.subject}
            for job in jobs]


@app.get("/api/v1/actions/{job_id}", response_model=JobDetail, tags=["actions"])
async def action_status(
    job_id: UUID,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobDetail:
    job = await session.get(ActionJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exécution inconnue")
    if job.requested_by_subject != principal.subject and "admin" not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Suivi non autorisé")
    targets = (await session.execute(
        select(ActionJobTarget, Server.name)
        .join(Server, Server.id == ActionJobTarget.server_id)
        .where(ActionJobTarget.job_id == job.id)
        .order_by(Server.name)
    )).all()
    return JobDetail(
        **job_response(job).model_dump(),
        result_summary=job.result_summary,
        targets=[{"server": name, "state": target.state, "output": target.sanitized_output or ""}
                 for target, name in targets],
    )


@app.get("/api/v1/actions", tags=["actions"])
async def action_history(
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict:
    filters = []
    if "admin" not in principal.roles:
        filters.append(ActionJob.requested_by_subject == principal.subject)
    total = await session.scalar(select(func.count()).select_from(ActionJob).where(*filters)) or 0
    query = select(ActionJob).where(*filters).order_by(ActionJob.created_at.desc()).offset(offset).limit(limit)
    jobs = list((await session.scalars(query)).all())
    if not jobs:
        return {"items": [], "total": total, "limit": limit, "offset": offset}
    rows = (await session.execute(
        select(ActionJobTarget, Server.name)
        .join(Server, Server.id == ActionJobTarget.server_id)
        .where(ActionJobTarget.job_id.in_([job.id for job in jobs]))
    )).all()
    targets_by_job: dict[UUID, list[dict]] = {}
    for target, server_name in rows:
        targets_by_job.setdefault(target.job_id, []).append({
            "server": server_name, "state": target.state, "output": target.sanitized_output or ""
        })
    items = [{
        "id": str(job.id), "action_id": job.action_id, "state": job.state,
        "requested_by": job.requested_by_username, "created_at": job.created_at,
        "finished_at": job.finished_at, "result_summary": job.result_summary,
        "targets": targets_by_job.get(job.id, []),
    } for job in jobs]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/v1/audit", tags=["audit"])
async def audit_events(
    principal: Annotated[Principal, Depends(require_permissions("audit.read"))],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    event_type: str | None = Query(None, max_length=80),
    outcome: str | None = Query(None, max_length=30),
    actor: str | None = Query(None, max_length=120),
) -> dict:
    filters = []
    if event_type:
        filters.append(AuditEvent.event_type == event_type)
    if outcome:
        filters.append(AuditEvent.outcome == outcome)
    if actor:
        filters.append(AuditEvent.actor_username.ilike(f"%{actor}%"))
    total = await session.scalar(select(func.count()).select_from(AuditEvent).where(*filters)) or 0
    query = select(AuditEvent).where(*filters).order_by(AuditEvent.created_at.desc()).offset(offset).limit(limit)
    events = list((await session.scalars(query)).all())
    items = [{"id": str(event.id), "type": event.event_type, "actor": event.actor_username,
             "actor_subject": event.actor_subject, "resource_type": event.resource_type,
             "resource_id": event.resource_id, "outcome": event.outcome, "details": event.details,
             "source_ip": event.source_ip, "created_at": event.created_at} for event in events]
    return {"items": items, "total": total, "limit": limit, "offset": offset}
