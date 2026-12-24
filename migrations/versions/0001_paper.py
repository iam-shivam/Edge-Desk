"""Single-user paper accounts, immutable command events and paired postings."""
from alembic import op
import sqlalchemy as sa

revision = "0001_paper"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_paper_accounts",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("updated", sa.String(40), nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False))
    op.create_table("edge_paper_events",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("revision", sa.BigInteger, primary_key=True),
        sa.Column("intent", sa.String(150), nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("command", sa.JSON, nullable=False),
        sa.Column("receipt", sa.JSON, nullable=False),
        sa.Column("accepted", sa.Boolean, nullable=False),
        sa.UniqueConstraint("account", "intent", name="uq_paper_intent"))
    op.create_table("edge_paper_postings",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("at", sa.String(40)),
        sa.Column("order_id", sa.BigInteger),
        sa.Column("symbol", sa.String(32)),
        sa.Column("memo", sa.Text, nullable=False),
        sa.Column("debit", sa.String(64), nullable=False),
        sa.Column("credit", sa.String(64), nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.ForeignKeyConstraint(["account","revision"],
                                ["edge_paper_events.account","edge_paper_events.revision"]),
        sa.CheckConstraint("amount > 0", name="positive_posting"),
        sa.CheckConstraint("debit <> credit", name="different_accounts"))


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
