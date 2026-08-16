"""Core inventory, jobs and audit tables."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_core"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "servers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("hostname", sa.String(255), nullable=False),
        sa.Column("ip_address", sa.String(45), nullable=False),
        sa.Column("operating_system", sa.String(120), nullable=False),
        sa.Column("os_family", sa.String(20), nullable=False),
        sa.Column("role", sa.String(80), nullable=False),
        sa.Column("environment", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("cpu_percent", sa.Integer(), nullable=False),
        sa.Column("memory_percent", sa.Integer(), nullable=False),
        sa.Column("disk_percent", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("allowed_services", postgresql.JSONB(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name"), sa.UniqueConstraint("hostname"),
    )
    op.create_index("ix_servers_name", "servers", ["name"])
    op.create_index("ix_servers_environment", "servers", ["environment"])
    op.create_index("ix_servers_status", "servers", ["status"])
    op.create_table(
        "action_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("action_id", sa.String(100), nullable=False),
        sa.Column("action_version", sa.Integer(), nullable=False),
        sa.Column("environment", sa.String(30), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("parameters", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_by_subject", sa.String(120), nullable=False),
        sa.Column("requested_by_username", sa.String(120), nullable=False),
        sa.Column("approved_by_subject", sa.String(120)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("queued_at", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("result_summary", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("action_id", "environment", "state", "requested_by_subject"):
        op.create_index(f"ix_action_jobs_{column}", "action_jobs", [column])
    op.create_table(
        "action_job_targets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("action_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("servers.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("sanitized_output", sa.Text()),
    )
    op.create_index("ix_action_job_targets_job_id", "action_job_targets", ["job_id"])
    op.create_index("ix_action_job_targets_server_id", "action_job_targets", ["server_id"])
    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("actor_subject", sa.String(120), nullable=False),
        sa.Column("actor_username", sa.String(120), nullable=False),
        sa.Column("resource_type", sa.String(60), nullable=False),
        sa.Column("resource_id", sa.String(120), nullable=False),
        sa.Column("outcome", sa.String(30), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("source_ip", sa.String(45)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("event_type", "actor_subject", "resource_type", "resource_id", "outcome", "created_at"):
        op.create_index(f"ix_audit_events_{column}", "audit_events", [column])


def downgrade() -> None:
    op.drop_table("audit_events")
    op.drop_table("action_job_targets")
    op.drop_table("action_jobs")
    op.drop_table("servers")
