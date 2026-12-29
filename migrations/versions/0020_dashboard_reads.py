"""Support the unfiltered case inbox and last 100 acknowledged events."""
from alembic import op
import sqlalchemy as sa

revision = "0020_dashboard_reads"
down_revision = "0019_surveillance"
branch_labels = None
depends_on = None


def upgrade():
    # Old queue index starts with (account, status). It still serves filtered reviews.
    op.create_index("ix_cases_recent", "edge_surveillance_cases",
                    ["account", sa.text("revision DESC"), "id"])
    # Read backwards for newest first. Include created for the latency calculation.
    sent = sa.text("first_delivered IS NOT NULL")
    op.create_index("ix_outbox_recent", "edge_outbox_events",
                    ["account", "first_delivered", "sequence", "created"],
                    sqlite_where=sent, postgresql_where=sent)


def downgrade():
    op.drop_index("ix_outbox_recent", table_name="edge_outbox_events")
    op.drop_index("ix_cases_recent", table_name="edge_surveillance_cases")
