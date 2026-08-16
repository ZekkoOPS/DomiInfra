"""Create a disposable autonomous agent enrollment for the Docker lab only."""

import asyncio
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, update

from .database import SessionFactory
from .enrollment import token_digest
from .models import EnrollmentToken, Server


async def main() -> None:
    if os.getenv("DOMIINFRA_LAB_EXECUTION_ENABLED", "").lower() != "true":
        raise RuntimeError("Lab bootstrap is disabled")

    token_path = Path(os.getenv("DOMIINFRA_LAB_TOKEN_PATH", "/enrollment/token"))
    async with SessionFactory() as session:
        server = await session.scalar(select(Server).where(Server.name == "lab-linux-agent"))
        if server is None:
            server = Server(
                name="lab-linux-agent",
                hostname="lab-linux-agent",
                ip_address="192.0.2.30",
                operating_system="Alpine Linux",
                os_family="Linux",
                role="Application",
                description="Agent Alloy autonome simulé (lab Docker)",
                environment="production",
                transport="agent",
                connection_port=0,
                credential_ref="",
                status="unknown",
                allowed_services=["domiinfra-lab-app"],
            )
            session.add(server)
            await session.flush()

        now = datetime.now(UTC)
        await session.execute(
            update(EnrollmentToken)
            .where(
                EnrollmentToken.server_id == server.id,
                EnrollmentToken.used_at.is_(None),
                EnrollmentToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        raw_token = secrets.token_urlsafe(48)
        session.add(
            EnrollmentToken(
                server_id=server.id,
                token_hash=token_digest(raw_token),
                created_by_subject="lab-bootstrap",
                expires_at=now + timedelta(minutes=15),
            )
        )
        await session.commit()

    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.unlink(missing_ok=True)
    token_path.write_text(raw_token, encoding="utf-8")
    token_path.chmod(0o400)
    print("Autonomous lab enrollment prepared (token intentionally hidden)")


if __name__ == "__main__":
    asyncio.run(main())
