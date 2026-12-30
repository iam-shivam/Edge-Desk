"""Carry a producer span across an asynchronous outbox handoff."""
from alembic import op
import sqlalchemy as sa

revision = "0021_trace_parent"
down_revision = "0020_dashboard_reads"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("edge_outbox_events", sa.Column("parent_span", sa.String(16)))


def downgrade():
    op.drop_column("edge_outbox_events", "parent_span")
