"""Immutable risk snapshots and a durable work item for every snapshot."""
from alembic import op
import sqlalchemy as sa

revision = "0002_risk"
down_revision = "0001_paper"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_risk_portfolios",
        sa.Column("portfolio_id", sa.Integer, primary_key=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), nullable=False),
        sa.Column("current_version", sa.Integer, nullable=False),
        sa.UniqueConstraint("account", "portfolio_id", name="uq_risk_portfolio_owner"),
        sa.CheckConstraint("current_version > 0", name="positive_current_version"))

    op.create_table("edge_risk_versions",
        sa.Column("version_id", sa.Integer, primary_key=True),
        sa.Column("account", sa.String(32), nullable=False),
        sa.Column("portfolio_id", sa.Integer, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("created_at", sa.Float(53), nullable=False),
        sa.Column("request_key", sa.String(150), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["account", "portfolio_id"],
                                ["edge_risk_portfolios.account", "edge_risk_portfolios.portfolio_id"]),
        sa.UniqueConstraint("account", "portfolio_id", "version", name="uq_risk_version"),
        sa.UniqueConstraint("account", "request_key", name="uq_risk_request"),
        sa.UniqueConstraint("account", "version_id", name="uq_risk_version_owner"),
        sa.CheckConstraint("version > 0", name="positive_risk_version"))

    # A shared primary key prevents a second job or result for the same input.
    # due_at is the next claim time, including lease expiry for running jobs.
    op.create_table("edge_risk_jobs",
        sa.Column("job_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("account", sa.String(32), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("recoveries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("retries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("due_at", sa.Float(53), nullable=False),
        sa.Column("updated_at", sa.Float(53), nullable=False),
        sa.Column("token", sa.String(32)),
        sa.Column("error", sa.Text),
        sa.Column("report", sa.JSON(none_as_null=True)),
        sa.ForeignKeyConstraint(["account", "job_id"],
                                ["edge_risk_versions.account", "edge_risk_versions.version_id"]),
        sa.CheckConstraint("status IN ('queued','running','retry','dead','done')", name="risk_status"),
        sa.CheckConstraint("(status = 'running') = (token IS NOT NULL)", name="risk_running_token"),
        sa.CheckConstraint("(status = 'done') = (report IS NOT NULL)", name="risk_done_report"),
        sa.CheckConstraint("attempts >= 0 AND retries >= 0 AND recoveries >= 0", name="risk_counters"))
    op.create_index("ix_risk_claim", "edge_risk_jobs", ["account", "status", "due_at", "job_id"])


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
