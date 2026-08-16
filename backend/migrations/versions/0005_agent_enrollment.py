"""agent enrollment and health tracking"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_agent_enrollment"
down_revision = "0004_purge_log_payloads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("server_agents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("servers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_type", sa.String(30), nullable=False, server_default="alloy"),
        sa.Column("status", sa.String(30), nullable=False, server_default="pending"),
        sa.Column("version", sa.String(40)), sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("certificate_serial", sa.String(160), unique=True), sa.Column("certificate_expires_at", sa.DateTime(timezone=True)),
        sa.Column("enrolled_at", sa.DateTime(timezone=True)), sa.Column("last_seen_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(300)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("server_id", "agent_type"))
    op.create_index("ix_server_agents_server_id", "server_agents", ["server_id"])
    op.create_index("ix_server_agents_status", "server_agents", ["status"])
    op.create_index("ix_server_agents_last_seen_at", "server_agents", ["last_seen_at"])
    op.create_table("enrollment_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("servers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_by_subject", sa.String(120), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_enrollment_tokens_server_id", "enrollment_tokens", ["server_id"])
    op.create_index("ix_enrollment_tokens_expires_at", "enrollment_tokens", ["expires_at"])
    op.create_index("ix_enrollment_tokens_created_by_subject", "enrollment_tokens", ["created_by_subject"])


def downgrade() -> None:
    op.drop_table("enrollment_tokens")
    op.drop_table("server_agents")
