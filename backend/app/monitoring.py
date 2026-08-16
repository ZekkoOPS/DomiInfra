from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .database import SessionFactory, get_session
from .models import Alert, AuditEvent, Server, ServerAgent
from .rbac import require_permissions
from .security import Principal, current_principal

router = APIRouter(prefix="/api/v1/alerts", tags=["monitoring"])
MONITORING_KINDS = {"agent_silent", "certificate_expiring", "server_critical"}


class AlertAcknowledgement(BaseModel):
    note: str = Field(min_length=3, max_length=500)


def serialize_alert(alert: Alert) -> dict:
    return {"id": str(alert.id), "kind": alert.kind, "severity": alert.severity, "status": alert.status,
            "server_id": str(alert.server_id) if alert.server_id else None, "server": alert.server_name,
            "title": alert.title, "message": alert.message, "details": alert.details,
            "first_seen_at": alert.first_seen_at, "last_seen_at": alert.last_seen_at,
            "acknowledged_at": alert.acknowledged_at,
            "acknowledged_by": alert.acknowledged_by_username,
            "acknowledgement_note": alert.acknowledgement_note, "resolved_at": alert.resolved_at}


async def _upsert_alert(session: AsyncSession, *, key: str, kind: str, severity: str, server: Server,
                        title: str, message: str, details: dict, now: datetime) -> None:
    alert = await session.scalar(select(Alert).where(Alert.active_key == key).with_for_update())
    if alert is None:
        session.add(Alert(active_key=key, kind=kind, severity=severity, status="open", server_id=server.id,
                          server_name=server.name, title=title, message=message, details=details,
                          first_seen_at=now, last_seen_at=now))
    else:
        alert.severity, alert.title, alert.message, alert.details, alert.last_seen_at = severity, title, message, details, now


async def evaluate_monitoring() -> dict[str, int]:
    now = datetime.now(UTC)
    active: set[str] = set()
    async with SessionFactory() as session:
        rows = (await session.execute(select(Server, ServerAgent).outerjoin(
            ServerAgent, ServerAgent.server_id == Server.id).where(Server.enabled.is_(True)))).all()
        for server, agent in rows:
            if agent is not None:
                silent_since = agent.last_seen_at or agent.enrolled_at or agent.created_at
                if silent_since and now - silent_since > timedelta(minutes=5):
                    key = f"agent_silent:{server.id}"; active.add(key)
                    minutes = int((now - silent_since).total_seconds() // 60)
                    await _upsert_alert(session, key=key, kind="agent_silent", severity="critical", server=server,
                                        title="Agent et journaux silencieux",
                                        message=f"Aucun journal reçu depuis {minutes} minutes.",
                                        details={"silent_minutes": minutes}, now=now)
                if agent.certificate_expires_at:
                    remaining = agent.certificate_expires_at - now
                    if remaining < timedelta(days=30):
                        key = f"certificate_expiring:{server.id}"; active.add(key)
                        days = max(0, int(remaining.total_seconds() // 86400))
                        severity = "critical" if remaining < timedelta(days=7) else "warning"
                        await _upsert_alert(session, key=key, kind="certificate_expiring", severity=severity,
                                            server=server, title="Certificat agent bientôt expiré",
                                            message=f"Le certificat mTLS expire dans {days} jour(s).",
                                            details={"days_remaining": days}, now=now)
            if server.status == "critical":
                key = f"server_critical:{server.id}"; active.add(key)
                await _upsert_alert(session, key=key, kind="server_critical", severity="critical", server=server,
                                    title="Serveur en état critique", message="Le dernier diagnostic a déclaré ce serveur critique.",
                                    details={"status": server.status}, now=now)

        alerts = (await session.scalars(select(Alert).where(Alert.active_key.is_not(None), Alert.kind.in_(MONITORING_KINDS)))).all()
        resolved = 0
        for alert in alerts:
            if alert.active_key not in active:
                alert.status, alert.resolved_at, alert.active_key = "resolved", now, None
                resolved += 1
        await session.commit()
        return {"active": len(active), "resolved": resolved}


@router.get("")
async def list_alerts(principal: Annotated[Principal, Depends(current_principal)],
                      session: Annotated[AsyncSession, Depends(get_session)],
                      state: Literal["active", "history", "all"] = Query("active"),
                      limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    query = select(Alert).order_by(Alert.last_seen_at.desc()).limit(limit)
    if state == "active":
        query = query.where(Alert.status.in_(["open", "acknowledged"]))
    elif state == "history":
        query = query.where(Alert.status == "resolved")
    return [serialize_alert(alert) for alert in (await session.scalars(query)).all()]


@router.post("/{alert_id}/acknowledge")
async def acknowledge_alert(alert_id: UUID, payload: AlertAcknowledgement, request: Request,
                            principal: Annotated[Principal, Depends(require_permissions("alerts.acknowledge"))],
                            session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    alert = await session.get(Alert, alert_id, with_for_update=True)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alerte inconnue")
    if alert.status == "resolved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Cette alerte est déjà résolue")
    now = datetime.now(UTC)
    alert.status, alert.acknowledged_at = "acknowledged", now
    alert.acknowledged_by_subject, alert.acknowledged_by_username = principal.subject, principal.username
    alert.acknowledgement_note = payload.note
    session.add(AuditEvent(event_type="alert.acknowledged", actor_subject=principal.subject,
                           actor_username=principal.username, resource_type="alert", resource_id=str(alert.id),
                           outcome="accepted", details={"note": payload.note},
                           source_ip=request.headers.get("x-real-ip") or (request.client.host if request.client else None)))
    await session.commit()
    return serialize_alert(alert)
