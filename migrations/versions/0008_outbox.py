"""Durable publication, idempotent financial audit consumer and action history."""
from alembic import op
import sqlalchemy as sa


revision = "0008_outbox"
down_revision = "0007_approvals"
branch_labels = None
depends_on = None


def upgrade():
    # INTEGER PRIMARY KEY is the auto-incrementing 64-bit row ID on SQLite.
    sequence = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
    epoch = sa.Float(53)
    op.create_table("edge_outbox_events",
        sa.Column("sequence", sequence, primary_key=True, autoincrement=True),
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), nullable=False),
        sa.Column("event_id", sa.String(32), nullable=False, unique=True),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("ref", sa.String(96), nullable=False),
        sa.Column("trace_id", sa.String(96)),
        sa.Column("actor", sa.String(64)),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("created", epoch, nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("total_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("recoveries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("deliveries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("duplicates", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt", epoch),
        sa.Column("lease_token", sa.String(32)),
        sa.Column("lease_until", epoch),
        sa.Column("delivered", epoch),
        sa.Column("first_delivered", epoch),
        sa.Column("last_error", sa.String(96), nullable=False, server_default=""),
        sa.UniqueConstraint("account","event_id", name="uq_outbox_scope"),
        sa.UniqueConstraint("account","kind","ref", name="uq_outbox_publication"),
        sa.CheckConstraint("status IN ('pending','processing','retry','dead','delivered')",
                           name="outbox_status"),
        sa.CheckConstraint("(status = 'processing' AND lease_token IS NOT NULL AND lease_until IS NOT NULL) "
                           "OR (status <> 'processing' AND lease_token IS NULL AND lease_until IS NULL)",
                           name="outbox_lease"),
        sa.CheckConstraint("(status IN ('pending','retry') AND next_attempt IS NOT NULL) "
                           "OR (status NOT IN ('pending','retry') AND next_attempt IS NULL)",
                           name="outbox_schedule"))
    op.create_index("ix_outbox_cursor","edge_outbox_events",["account","sequence"])
    op.create_index("ix_outbox_due","edge_outbox_events",["account","status","next_attempt"])
    op.create_index("ix_outbox_expiry","edge_outbox_events",["account","status","lease_until"])
    op.create_index("ix_outbox_trace","edge_outbox_events",["account","trace_id","sequence"])

    # A distinct transaction writes the consumer's deduplication key and
    # monetary effect in a single insert, before acknowledging the delivery.
    op.create_table("edge_outbox_audit",
        sa.Column("account", sa.String(32), primary_key=True),
        sa.Column("event_id", sa.String(32), primary_key=True),
        sa.Column("sequence", sa.BigInteger, nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("ref", sa.String(96), nullable=False),
        sa.Column("actor", sa.String(64)),
        sa.Column("trace_id", sa.String(96)),
        sa.Column("book", sa.String(16)),
        sa.Column("cash_delta", sa.BigInteger, nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("indexed_at", epoch, nullable=False),
        sa.ForeignKeyConstraint(["account","event_id"],["edge_outbox_events.account","edge_outbox_events.event_id"]),
        sa.UniqueConstraint("account","sequence",name="uq_outbox_audit_sequence"),
        sa.CheckConstraint("cash_delta = 0 OR (book IS NOT NULL AND book IN ('paper','settlement'))",
                           name="outbox_monetary_book"))

    op.create_table("edge_outbox_actions",
        sa.Column("id", sequence, primary_key=True, autoincrement=True),
        sa.Column("account", sa.String(32), nullable=False),
        sa.Column("event_id", sa.String(32), nullable=False),
        sa.Column("at", epoch, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(64)),
        sa.Column("note", sa.String(240), nullable=False),
        sa.Column("request_key", sa.String(96)),
        sa.ForeignKeyConstraint(["account","event_id"],["edge_outbox_events.account","edge_outbox_events.event_id"]),
        sa.UniqueConstraint("account","actor","request_key",name="uq_outbox_manual_key"))
    op.create_index("ix_outbox_history","edge_outbox_actions",["account","event_id","id"])


def downgrade():
    raise RuntimeError("Rollback requires a verified backup. No destructive downgrade provided.")
