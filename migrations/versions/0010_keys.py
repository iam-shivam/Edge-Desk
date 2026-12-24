"""Read-only team API credentials. User permissions remain authoritative."""
from alembic import op
import sqlalchemy as sa

revision = "0010_keys"
down_revision = "0009_event_history"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_api_keys",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account", sa.String(32), nullable=False),
        sa.Column("owner_id", sa.Integer, nullable=False),
        sa.Column("issued_role", sa.String(12), nullable=False),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("hint", sa.String(16), nullable=False),
        sa.Column("scopes", sa.JSON, nullable=False),
        sa.Column("created", sa.Float(53), nullable=False),
        sa.Column("expires", sa.Float(53), nullable=False),
        sa.Column("expires_days", sa.Integer, nullable=False),
        sa.Column("last_used", sa.Float(53)),
        sa.Column("revoked", sa.Float(53)),
        sa.Column("retired", sa.String(12)),
        sa.ForeignKeyConstraint(["account", "owner_id"],
                                ["edge_identity_users.account", "edge_identity_users.id"]),
        sa.UniqueConstraint("account", "digest", name="uq_key_digest"),
        sa.CheckConstraint("expires_days BETWEEN 1 AND 30 AND expires > created", name="key_expiry"),
        sa.CheckConstraint("(revoked IS NULL AND retired IS NULL) OR "
                           "(revoked IS NOT NULL AND retired IS NOT NULL AND retired IN ('rotated','revoked'))",
                           name="key_retirement"))
    op.create_index("ix_key_owner", "edge_api_keys", ["account", "owner_id", "revoked", "expires"])


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
