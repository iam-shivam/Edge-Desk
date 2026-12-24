"""Account-scoped research snapshots, durable fold checkpoints and command receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0004_experiments"
down_revision = "0003_replay"
branch_labels = None
depends_on = None


def upgrade():
    # Rerunning frozen input reuses the same immutable data, even if the feed changed.
    op.create_table("edge_experiment_inputs",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("payload", sa.JSON, nullable=False))

    op.create_table("edge_experiment_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account", sa.String(32), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("parent_id", sa.Integer),
        sa.Column("name", sa.String(72), nullable=False),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("first_day", sa.String(10), nullable=False),
        sa.Column("last_day", sa.String(10), nullable=False),
        sa.Column("days", sa.Integer, nullable=False),
        sa.Column("total", sa.Integer, nullable=False),
        sa.Column("completed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created", sa.Float(53), nullable=False),
        sa.Column("started", sa.Float(53)),
        sa.Column("updated", sa.Float(53), nullable=False),
        sa.Column("due_at", sa.Float(53), nullable=False),
        sa.Column("token", sa.String(32)),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("recoveries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("streak", sa.Integer, nullable=False, server_default="0"),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("summary", sa.JSON(none_as_null=True)),
        sa.Column("report", sa.JSON(none_as_null=True)),
        sa.Column("report_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["account", "digest"], ["edge_experiment_inputs.account", "edge_experiment_inputs.digest"]),
        sa.UniqueConstraint("account", "id", name="uq_experiment_owner"),
        sa.ForeignKeyConstraint(["account", "parent_id"], ["edge_experiment_runs.account", "edge_experiment_runs.id"]),
        sa.CheckConstraint("status IN ('queued','running','retry','failed','completed','cancelled')",
                           name="experiment_status"),
        sa.CheckConstraint("(status = 'running') = (token IS NOT NULL)", name="experiment_token"),
        sa.CheckConstraint("completed BETWEEN 0 AND total AND total > 0", name="experiment_folds"),
        sa.CheckConstraint("status <> 'completed' OR (report IS NOT NULL AND completed = total)",
                           name="experiment_report"))
    op.create_index("ix_experiment_claim", "edge_experiment_runs", ["account", "status", "due_at", "id"])

    op.create_table("edge_experiment_receipts",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("request_key", sa.String(96), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("run_id", sa.Integer, nullable=False),
        sa.ForeignKeyConstraint(["account", "run_id"], ["edge_experiment_runs.account", "edge_experiment_runs.id"]))


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
