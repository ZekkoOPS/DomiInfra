import asyncio
import re
import subprocess
from datetime import UTC, datetime
from uuid import UUID

from celery import Celery
from celery.signals import worker_ready
from sqlalchemy import select

from .config import get_settings
from .database import SessionFactory, engine
from .models import ActionJob, ActionJobTarget, AuditEvent, Server
from .monitoring import evaluate_monitoring
from .executor import execute_target

settings = get_settings()
celery_app = Celery("domiinfra", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(task_serializer="json", accept_content=["json"], result_serializer="json",
                       task_acks_late=True, worker_prefetch_multiplier=1, task_time_limit=600)
celery_app.conf.beat_schedule = {
    "evaluate-monitoring-every-30-seconds": {
        "task": "domiinfra.monitoring.evaluate",
        "schedule": 30.0,
    },
}

LAB_HOSTS = {"lab-linux-healthy", "lab-linux-degraded"}
DIAGNOSTIC_COMMAND = "df -P /; uname -srm; cat /var/lib/domiinfra-lab-service"
LOG_SOURCES = {"application": "/var/log/domiinfra-lab/application.log"}


def _diagnose(server: Server) -> tuple[str, int]:
    if not settings.lab_execution_enabled or server.hostname not in LAB_HOSTS or server.transport != "ssh":
        raise RuntimeError("Exécution refusée : cette cible n'appartient pas au lab explicitement autorisé")
    command = ["ssh", "-i", settings.lab_ssh_key_path, "-p", str(server.connection_port),
               "-o", f"UserKnownHostsFile={settings.lab_known_hosts_path}",
               "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
               f"domiinfra@{server.hostname}", DIAGNOSTIC_COMMAND]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    output = (result.stdout + result.stderr)[:20_000]
    if result.returncode:
        raise RuntimeError(output or f"SSH a terminé avec le code {result.returncode}")
    match = re.search(r"\s(\d+)%\s+/\s*$", result.stdout, re.MULTILINE)
    return output, int(match.group(1)) if match else 0


def _read_logs(server: Server, source: str, lines: int) -> str:
    if not settings.lab_execution_enabled or server.hostname not in LAB_HOSTS or server.transport != "ssh":
        raise RuntimeError("Lecture refusée : cible hors du lab autorisé")
    path = LOG_SOURCES.get(source)
    if path is None or lines not in {50, 100, 200, 500}:
        raise RuntimeError("Source ou limite de journal non autorisée")
    command = ["ssh", "-i", settings.lab_ssh_key_path, "-p", str(server.connection_port),
               "-o", f"UserKnownHostsFile={settings.lab_known_hosts_path}",
               "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
               f"domiinfra@{server.hostname}", f"tail -n {lines} {path}"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False)
    output = (result.stdout + result.stderr)[:100_000]
    if result.returncode:
        raise RuntimeError(output or f"SSH a terminé avec le code {result.returncode}")
    return output


async def _execute_job(job_id: str) -> dict[str, object]:
    async with SessionFactory() as session:
        job = await session.get(ActionJob, UUID(job_id), with_for_update=True)
        if job is None or job.state != "queued":
            return {"job_id": job_id, "state": "ignored"}
        job.state, job.started_at = "running", datetime.now(UTC)
        await session.commit()

    failures = 0
    async with SessionFactory() as session:
        rows = (await session.execute(select(ActionJobTarget, Server).join(Server, Server.id == ActionJobTarget.server_id)
                                      .where(ActionJobTarget.job_id == UUID(job_id)))).all()
        for target, server in rows:
            target.state = "running"
            await session.commit()
            try:
                if job.action_id == "disk_usage_check" and settings.lab_execution_enabled and server.hostname in LAB_HOSTS:
                    output, disk = await asyncio.to_thread(_diagnose, server)
                elif job.action_id == "log_read":
                    output = await asyncio.to_thread(_read_logs, server, str(job.parameters["source"]), int(job.parameters["lines"]))
                    disk = server.disk_percent
                else:
                    result = await execute_target(job, server)
                    output, disk = result.output, server.disk_percent
                    if not result.succeeded:
                        raise RuntimeError(output or "Ansible a signalé un échec")
                target.state, target.sanitized_output = "succeeded", output
                server.disk_percent, server.last_seen_at = disk, datetime.now(UTC)
                if job.action_id == "disk_usage_check" and settings.lab_execution_enabled and server.hostname in LAB_HOSTS:
                    server.status = "critical" if "stopped" in output else "warning" if disk >= 80 else "healthy"
            except Exception as exc:
                failures += 1
                target.state, target.sanitized_output = "failed", str(exc)[:20_000]
                server.status = "critical"
            await session.commit()
        job = await session.get(ActionJob, UUID(job_id), with_for_update=True)
        job.state = "failed" if failures or not rows else "succeeded"
        job.finished_at = datetime.now(UTC)
        job.result_summary = {"targets": len(rows), "failed": failures if rows else 1}
        session.add(AuditEvent(
            event_type="action.completed",
            actor_subject="system:worker",
            actor_username="Worker DomiInfra",
            resource_type="action_job",
            resource_id=str(job.id),
            outcome=job.state,
            details={"action_id": job.action_id, "targets": len(rows), "failed": failures if rows else 1},
        ))
        await session.commit()
        return {"job_id": job_id, "state": job.state}


@celery_app.task(name="domiinfra.jobs.execute")
def execute_job(job_id: str) -> dict[str, object]:
    async def run() -> dict[str, object]:
        try:
            return await _execute_job(job_id)
        finally:
            await engine.dispose()
    return asyncio.run(run())


@celery_app.task(name="domiinfra.monitoring.evaluate")
def evaluate_monitoring_task() -> dict[str, int]:
    async def run() -> dict[str, int]:
        try:
            return await evaluate_monitoring()
        finally:
            await engine.dispose()
    return asyncio.run(run())


async def _queued_job_ids() -> list[str]:
    async with SessionFactory() as session:
        ids = (await session.scalars(
            select(ActionJob.id).where(ActionJob.state == "queued").order_by(ActionJob.created_at)
        )).all()
        return [str(job_id) for job_id in ids]


@worker_ready.connect
def resume_queued_jobs(**_: object) -> None:
    """Recover jobs persisted before a worker restart or transient infrastructure failure."""
    async def load() -> list[str]:
        try:
            return await _queued_job_ids()
        finally:
            await engine.dispose()
    for job_id in asyncio.run(load()):
        execute_job.delay(job_id)
    evaluate_monitoring_task.delay()
