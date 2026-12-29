"""Frozen execution experiments and reviewable, versioned surveillance evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0018_intelligence"
down_revision = "0017_exchange_journal"
branch_labels = None
depends_on = None


def account():
    return sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"),
                     primary_key=True)


def upgrade():
    op.create_table("edge_impact_runs", account(),
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("intent", sa.String(96), nullable=False),
        sa.Column("actor", sa.String(48), nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("symbol", sa.String(30), nullable=False),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("source", sa.JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("lease", sa.BigInteger),
        sa.Column("result", sa.JSON),
        sa.UniqueConstraint("account", "intent"),
        sa.CheckConstraint("status IN ('queued','running','done','failed')"))
    op.create_index("ix_impact_queue", "edge_impact_runs", ["account", "status", "at"])
    op.create_table("edge_surveillance_cases", account(),
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("rule", sa.String(32), nullable=False),
        sa.Column("symbol", sa.String(30), nullable=False),
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("evidence", sa.JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.CheckConstraint("score BETWEEN 0 AND 100"),
        sa.CheckConstraint("status IN ('OPEN','REVIEW','ESCALATED','DISMISSED','CLOSED')"))
    op.create_index("ix_surveillance_queue", "edge_surveillance_cases",
                    ["account", "status", "revision"])
    op.create_table("edge_surveillance_actions", account(),
        sa.Column("case_id", sa.String(64), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("intent", sa.String(96), nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(48), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.UniqueConstraint("account", "intent"),
        sa.ForeignKeyConstraint(["account", "case_id"],
                                ["edge_surveillance_cases.account", "edge_surveillance_cases.id"]))
    op.create_table("edge_surveillance_scans", account(),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("version", sa.Integer, nullable=False))


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back surveillance history.")
