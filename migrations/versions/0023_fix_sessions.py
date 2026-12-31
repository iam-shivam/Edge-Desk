"""Durable simulated FIX accounts and per-session wire journals."""
from alembic import op
from sqlalchemy import text

from edgedesk.trading.fix_schema import sessions, frames

revision = "0023_fix_sessions"
down_revision = "0022_recovery_control"
branch_labels = None
depends_on = None


def upgrade():
    sessions.create(op.get_bind())
    frames.create(op.get_bind())


def downgrade():
    if op.get_bind().execute(text("SELECT 1 FROM edge_fix_sessions")).first():
        raise RuntimeError("Archive and remove simulated FIX sessions before downgrade.")
    frames.drop(op.get_bind())
    sessions.drop(op.get_bind())
