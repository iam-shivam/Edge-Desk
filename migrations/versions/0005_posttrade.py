"""Append-only settlement, statement and audit records."""
from alembic import op
import sqlalchemy as sa


revision = "0005_posttrade"
down_revision = "0004_experiments"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_posttrade_events",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("version", sa.BigInteger, primary_key=True),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("event", sa.JSON, nullable=False),
        sa.UniqueConstraint("account", "request_key", name="uq_posttrade_request"),
        sa.ForeignKeyConstraint(["account", "revision"],
                                ["edge_paper_events.account", "edge_paper_events.revision"]),
        sa.CheckConstraint("version > 0", name="positive_posttrade_version"))


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
