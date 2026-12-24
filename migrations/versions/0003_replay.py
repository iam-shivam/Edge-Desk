"""Opt-in private, immutable market replay runs."""
from alembic import op
import sqlalchemy as sa

revision = "0003_replay"
down_revision = "0002_risk"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_replay_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("created", sa.String(40), nullable=False),
        sa.Column("symbol", sa.String(24), nullable=False),
        sa.Column("origin", sa.String(32), nullable=False),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("model", sa.String(32), nullable=False),
        sa.Column("cursor", sa.Integer, nullable=False),
        sa.Column("engine_version", sa.Integer, nullable=False),
        sa.Column("bars", sa.JSON, nullable=False),
        sa.Column("plan", sa.JSON, nullable=False),
        sa.Column("summary", sa.JSON, nullable=False),
        sa.UniqueConstraint("account","digest", name="uq_replay_account_run"),
        sa.CheckConstraint("cursor BETWEEN 1 AND 75", name="replay_cursor"))
    op.create_index("ix_replay_list", "edge_replay_runs", ["account", "id"])


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
