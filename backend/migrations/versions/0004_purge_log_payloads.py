"""remove log contents from the relational audit database"""
from alembic import op

revision = "0004_purge_log_payloads"
down_revision = "0003_remove_demo_servers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE action_job_targets AS target
        SET sanitized_output = NULL
        FROM action_jobs AS job
        WHERE target.job_id = job.id AND job.action_id = 'log_read'
    """)


def downgrade() -> None:
    pass
