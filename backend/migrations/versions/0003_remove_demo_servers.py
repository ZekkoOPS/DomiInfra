"""remove demo inventory"""
from alembic import op

revision = "0003_remove_demo_servers"
down_revision = "0002_inventory_connections"
branch_labels = None
depends_on = None

DEMO_IDS = "'d180c7b1-71c4-4c48-8459-4290521a0101','d180c7b1-71c4-4c48-8459-4290521a0102','d180c7b1-71c4-4c48-8459-4290521a0103','d180c7b1-71c4-4c48-8459-4290521a0104'"


def upgrade() -> None:
    op.execute(f"DELETE FROM action_job_targets WHERE server_id IN ({DEMO_IDS})")
    op.execute(f"DELETE FROM servers WHERE id IN ({DEMO_IDS})")


def downgrade() -> None:
    pass
