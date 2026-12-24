"""Per-source request windows, IST work budgets and immutable limit changes."""
from alembic import op
import sqlalchemy as sa


revision = "0011_quotas"
down_revision = "0010_keys"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_quota_policies",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.Column("credential_rpm", sa.Integer, nullable=False),
        sa.Column("account_rpm", sa.Integer, nullable=False),
        sa.Column("daily_jobs", sa.Integer, nullable=False),
        sa.Column("active_jobs", sa.Integer, nullable=False),
        sa.Column("minute", sa.BigInteger, nullable=False),
        sa.Column("requests", sa.Integer, nullable=False),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("risk", sa.Integer, nullable=False),
        sa.Column("experiment", sa.Integer, nullable=False),
        sa.Column("replay", sa.Integer, nullable=False),
        sa.CheckConstraint("credential_rpm BETWEEN 1 AND 60000 AND account_rpm BETWEEN 1 AND 600000 "
                           "AND daily_jobs BETWEEN 1 AND 100000 AND active_jobs BETWEEN 1 AND 1000",
                           name="quota_bounds"),
        sa.CheckConstraint("version >= 0 AND requests >= 0 AND risk >= 0 AND experiment >= 0 AND replay >= 0",
                           name="quota_counters"))
    # Only successful requests allocate a row. A minute rollover clears all
    # credential rows for the source without recording URLs or credential values.
    op.create_table("edge_quota_buckets",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_quota_policies.account"), primary_key=True),
        sa.Column("subject", sa.String(28), primary_key=True),
        sa.Column("requests", sa.Integer, nullable=False),
        sa.CheckConstraint("requests > 0", name="positive_quota_bucket"))
    op.create_table("edge_quota_history",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_quota_policies.account"), primary_key=True),
        sa.Column("version", sa.BigInteger, primary_key=True),
        sa.Column("actor_id", sa.Integer, nullable=False),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("at", sa.Float(53), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("previous_limits", sa.JSON, nullable=False),
        sa.Column("new_limits", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["account","actor_id"],["edge_identity_users.account","edge_identity_users.id"]),
        sa.UniqueConstraint("account","actor_id","request_key",name="uq_quota_change"),
        sa.CheckConstraint("version > 0", name="positive_quota_version"))


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back quota configuration and history.")
