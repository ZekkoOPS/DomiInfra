"""Pin action catalog and playbook fingerprints on jobs.

Revision ID: 0010_action_integrity
Revises: 0009_three_roles
"""

from alembic import op
import sqlalchemy as sa

revision = "0010_action_integrity"
down_revision = "0009_three_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("action_jobs", sa.Column("catalog_sha256", sa.String(length=64), nullable=True))
    op.add_column("action_jobs", sa.Column("playbook_sha256", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("action_jobs", "playbook_sha256")
    op.drop_column("action_jobs", "catalog_sha256")
