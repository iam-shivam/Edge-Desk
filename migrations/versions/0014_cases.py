"""Account-scoped statement breaks and immutable decision receipts."""
from alembic import op
import sqlalchemy as sa


revision = "0014_cases"
down_revision = "0013_daily_close"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_recon_cases",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), nullable=False),
        sa.Column("as_of", sa.String(10), nullable=False),
        sa.Column("statement_digest", sa.String(64), nullable=False),
        sa.Column("opening_revision", sa.Integer, nullable=False),
        sa.Column("opening_version", sa.Integer, nullable=False),
        sa.Column("differences", sa.JSON, nullable=False),
        sa.Column("maker", sa.String(40), nullable=False),
        sa.Column("owner", sa.String(40)),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("created", sa.String(40), nullable=False),
        sa.Column("updated", sa.String(40), nullable=False),
        sa.Column("resolved", sa.String(40)),
        sa.Column("approval_id", sa.Integer),
        sa.Column("recheck", sa.JSON(none_as_null=True)),
        sa.UniqueConstraint("account", "id", name="uq_recon_case_scope"),
        sa.UniqueConstraint("account", "as_of", "statement_digest", name="uq_recon_statement"),
        sa.CheckConstraint("state IN ('open','investigating','pending_review','resolved')",
                           name="recon_state"),
        sa.CheckConstraint("version > 0", name="recon_version"))
    op.create_index("ix_recon_status", "edge_recon_cases", ["account","state","updated"])
    # Include a receipt without a version for a successful match or duplicate.
    # These need idempotency but must never add a spurious transition to the case.
    op.create_table("edge_recon_receipts",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("actor_id", sa.Integer, primary_key=True),
        sa.Column("request_key", sa.String(96), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("case_id", sa.Integer),
        sa.Column("version", sa.Integer),
        sa.Column("event", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["account","actor_id"], ["edge_identity_users.account","edge_identity_users.id"]),
        sa.ForeignKeyConstraint(["account","case_id"], ["edge_recon_cases.account","edge_recon_cases.id"]),
        sa.UniqueConstraint("account", "case_id", "version", name="uq_recon_history"),
        sa.CheckConstraint("version IS NULL OR (version > 0 AND case_id IS NOT NULL)", name="recon_transition"))


def downgrade():
    raise RuntimeError("Use a verified backup to roll back reconciliation cases.")
