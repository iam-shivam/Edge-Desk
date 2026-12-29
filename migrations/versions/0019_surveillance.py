"""Authenticated paper checkpoint, versioned settings and approval history."""
from alembic import op
import sqlalchemy as sa

revision = "0019_surveillance"
down_revision = "0018_intelligence"
branch_labels = None
depends_on = None


def account():
    return sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"),
                     primary_key=True)


def upgrade():
    op.create_table("edge_surveillance_checkpoints", account(),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("model", sa.String(40), nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("windows", sa.JSON, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False))
    op.create_table("edge_surveillance_policies", account(),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("maker", sa.String(48), nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("checker", sa.String(48)),
        sa.Column("decision_at", sa.String(40)),
        sa.Column("reason", sa.String(500)),
        sa.Column("effective", sa.BigInteger),
        sa.CheckConstraint("status IN ('PENDING','APPROVED','REJECTED')"))
    op.create_table("edge_surveillance_intents", account(),
        sa.Column("intent", sa.String(96), primary_key=True),
        sa.Column("actor", sa.String(48), nullable=False),
        sa.Column("command", sa.JSON, nullable=False),
        sa.Column("receipt", sa.JSON, nullable=False))


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back surveillance state.")
