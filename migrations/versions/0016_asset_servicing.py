"""Paper entitlements, decision trail and point-in-time portfolio valuations."""
from alembic import op
import sqlalchemy as sa

revision = "0016_asset_servicing"
down_revision = "0015_trade_batches"
branch_labels = None
depends_on = None


def account():
    return sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), nullable=False)


def upgrade():
    op.create_table("edge_actions", account(),
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("reference", sa.String(48), nullable=False),
        sa.Column("active_key", sa.String(80)),
        sa.Column("terms", sa.JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("maker_id", sa.Integer, nullable=False),
        sa.Column("maker", sa.String(40), nullable=False),
        sa.Column("checker_id", sa.Integer),
        sa.Column("checker", sa.String(40)),
        sa.Column("frozen", sa.JSON(none_as_null=True)),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("settlement_version", sa.Integer),
        sa.Column("reported_cash", sa.BigInteger),
        sa.Column("reported_shares", sa.Integer),
        sa.Column("case_id", sa.Integer),
        sa.ForeignKeyConstraint(["account","case_id"], ["edge_recon_cases.account","edge_recon_cases.id"]),
        sa.UniqueConstraint("account", "id", name="uq_action_scope"),
        sa.UniqueConstraint("account", "reference", name="uq_action_ref"),
        sa.UniqueConstraint("account", "active_key", name="uq_action_date"),
        sa.UniqueConstraint("account", "case_id", name="uq_action_case"),
        sa.UniqueConstraint("account", "settlement_version", name="uq_action_posting"),
        sa.CheckConstraint("status IN ('scheduled','review','ineligible','frozen','approved','paid','cancelled')",
                           name="action_status"))
    op.create_index("ix_action_queue", "edge_actions", ["account","status"])
    op.create_table("edge_action_history",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("action_id", sa.Integer, primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("event", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["account","action_id"], ["edge_actions.account","edge_actions.id"]))
    op.create_table("edge_nav_snapshots", account(),
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("as_of", sa.String(10), nullable=False),
        sa.Column("created", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("action_version", sa.Integer, nullable=False),
        sa.Column("report", sa.JSON, nullable=False),
        sa.UniqueConstraint("account","id",name="uq_nav_scope"))
    op.create_index("ix_nav_day", "edge_nav_snapshots", ["account","as_of","id"])
    op.create_table("edge_servicing_receipts",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("actor_id", sa.Integer, primary_key=True),
        sa.Column("request_key", sa.String(96), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("message", sa.String(200), nullable=False),
        sa.Column("snapshot_id", sa.Integer),
        sa.ForeignKeyConstraint(["account","snapshot_id"], ["edge_nav_snapshots.account","edge_nav_snapshots.id"]))


def downgrade():
    raise RuntimeError("Use a verified backup to roll back corporate actions and NAV history.")
