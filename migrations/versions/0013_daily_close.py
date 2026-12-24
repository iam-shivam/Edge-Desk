"""Per-book close policy, leased daily audit jobs and operator decisions."""
from alembic import op
import sqlalchemy as sa


revision = "0013_daily_close"
down_revision = "0012_workspaces"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_close_policy",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.Column("enabled", sa.Boolean),
        sa.Column("observed", sa.String(10)),
        sa.CheckConstraint("version >= 0", name="close_policy_version"))
    # Each account has its own database or schema. The source and business date
    # uniquely identify a daily audit within that book.
    op.create_table("edge_close_jobs",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_close_policy.account"), primary_key=True),
        sa.Column("business_date", sa.String(10), primary_key=True),
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("streak", sa.Integer, nullable=False),
        sa.Column("token", sa.String(32)),
        sa.Column("due", sa.Float(53)),
        sa.Column("updated", sa.Float(53), nullable=False),
        sa.Column("audit_version", sa.Integer),
        sa.Column("audit_ok", sa.Boolean),
        sa.Column("message", sa.String(200), nullable=False),
        sa.CheckConstraint("version >= 1 AND attempts >= 0 AND streak >= 0", name="close_job_counters"),
        sa.CheckConstraint("status IN ('pending','running','retry','failed','skipped','completed','missed')",
                           name="close_job_status"))
    op.create_table("edge_close_history",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_close_policy.account"), nullable=False),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("business_date", sa.String(10)),
        sa.Column("at", sa.Float(53), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("account", "actor", "request_key", name="uq_close_operator_request"))


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back daily audits and operator actions.")
