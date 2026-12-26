"""Scoped exchange history, snapshot checkpoints and committed high water marks."""
from alembic import op
import sqlalchemy as sa

revision = "0017_exchange_journal"
down_revision = "0016_asset_servicing"
branch_labels = None
depends_on = None


def scope():
    return (sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
            sa.Column("symbol", sa.String(30), primary_key=True))


def upgrade():
    op.create_table("edge_depth_heads", *scope(),
        sa.Column("seq", sa.BigInteger, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False))
    op.create_table("edge_depth_events", *scope(),
        sa.Column("seq", sa.BigInteger, primary_key=True),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("previous", sa.String(64), nullable=False),
        sa.Column("result", sa.String(64), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.CheckConstraint("seq > 0", name="depth_positive_seq"))
    op.create_index("ix_depth_revision", "edge_depth_events", ["account", "symbol", "revision"])
    op.create_table("edge_depth_snapshots", *scope(),
        sa.Column("seq", sa.BigInteger, primary_key=True),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("state", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["account","symbol","seq"],
            ["edge_depth_events.account","edge_depth_events.symbol","edge_depth_events.seq"]))


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back the exchange history.")
