"""Versioned charge schedules, trade reconciliation work and receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0015_trade_batches"
down_revision = "0014_cases"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_charge_settings",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("created", sa.String(40), nullable=False),
        sa.Column("settings", sa.JSON, nullable=False))
    op.create_table("edge_trade_batches",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), nullable=False),
        sa.Column("trade_date", sa.String(10), nullable=False),
        sa.Column("created", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("actor_id", sa.Integer, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("settings_version", sa.Integer, nullable=False),
        sa.Column("settings", sa.JSON, nullable=False),
        sa.Column("digest", sa.String(64)),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("message", sa.String(200), nullable=False),
        sa.Column("pending", sa.JSON(none_as_null=True)),
        sa.Column("summary", sa.JSON(none_as_null=True)),
        sa.Column("report", sa.JSON(none_as_null=True)),
        sa.Column("case_id", sa.Integer),
        sa.ForeignKeyConstraint(["account","case_id"], ["edge_recon_cases.account","edge_recon_cases.id"]),
        sa.UniqueConstraint("account", "id", name="uq_trade_batch_scope"),
        sa.UniqueConstraint("account", "digest", name="uq_trade_snapshot"),
        sa.UniqueConstraint("account", "case_id", name="uq_trade_case"),
        sa.CheckConstraint("status IN ('queued','completed','failed')", name="trade_status"))
    op.create_index("ix_trade_work", "edge_trade_batches", ["account", "status", "id"])
    op.create_table("edge_trade_requests",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("actor_id", sa.Integer, primary_key=True),
        sa.Column("request_key", sa.String(96), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("batch_id", sa.Integer),
        sa.ForeignKeyConstraint(["account","batch_id"], ["edge_trade_batches.account","edge_trade_batches.id"]))


def downgrade():
    raise RuntimeError("Use a verified backup to roll back trade reconciliation.")
