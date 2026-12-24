"""Immutable two-person controls for selected paper-account changes."""
from alembic import op
import sqlalchemy as sa


revision = "0007_approvals"
down_revision = "0006_identity"
branch_labels = None
depends_on = None


def upgrade():
    # A proposal and its terminal decision use separate rows. The composite
    # uniqueness constraint permits at most one decision even across workers.
    op.create_table("edge_approval_events",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("sequence", sa.BigInteger, primary_key=True),
        sa.Column("proposal", sa.BigInteger, nullable=False),
        sa.Column("phase", sa.String(10), nullable=False),
        sa.Column("actor_id", sa.Integer, nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("event", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["account","actor_id"],
                                ["edge_identity_users.account","edge_identity_users.id"]),
        sa.UniqueConstraint("account","proposal","phase", name="uq_approval_transition"),
        sa.UniqueConstraint("account","actor_id","request_key", name="uq_approval_retry"),
        sa.CheckConstraint("proposal > 0 AND ((phase = 'PROPOSAL' AND proposal = sequence) "
                           "OR (phase = 'DECISION' AND proposal < sequence))", name="approval_flow"))


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
