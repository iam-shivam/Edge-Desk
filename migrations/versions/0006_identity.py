"""Local team identities, rotating sessions, login throttles and security history."""
from alembic import op
import sqlalchemy as sa

revision = "0006_identity"
down_revision = "0005_posttrade"
branch_labels = None
depends_on = None


def upgrade():
    # A source lock serializes staff actions without locking the paper account.
    op.create_table("edge_identity_realms",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True))
    op.create_table("edge_identity_users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_identity_realms.account"), nullable=False),
        sa.Column("username", sa.String(40), nullable=False),
        sa.Column("password_hash", sa.Text, nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("created", sa.Float(53), nullable=False),
        sa.UniqueConstraint("account", "username", name="uq_identity_username"),
        sa.UniqueConstraint("account", "id", name="uq_identity_owner"),
        sa.CheckConstraint("role IN ('admin','risk','trader','analyst','auditor')", name="identity_role"))
    op.create_table("edge_identity_sessions",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("account", sa.String(32), nullable=False),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("epoch", sa.String(64), nullable=False),
        sa.Column("jti", sa.String(32), nullable=False),
        sa.Column("refresh_hash", sa.String(64), nullable=False),
        sa.Column("created", sa.Float(53), nullable=False),
        sa.Column("expires", sa.Float(53), nullable=False),
        sa.Column("revoked", sa.Float(53)),
        sa.ForeignKeyConstraint(["account", "user_id"], ["edge_identity_users.account", "edge_identity_users.id"]))
    op.create_index("ix_identity_sessions", "edge_identity_sessions", ["account", "user_id", "expires"])
    op.create_table("edge_identity_throttles",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_identity_realms.account"), primary_key=True),
        sa.Column("subject", sa.String(64), primary_key=True),
        sa.Column("failed", sa.Integer, nullable=False),
        sa.Column("until", sa.Float(53), nullable=False))
    op.create_table("edge_identity_history",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_identity_realms.account"), nullable=False),
        sa.Column("at", sa.Float(53), nullable=False),
        sa.Column("event", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(40)),
        sa.Column("target", sa.String(40)),
        sa.Column("detail", sa.String(160), nullable=False))
    op.create_index("ix_identity_history", "edge_identity_history", ["account", "id"])


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
