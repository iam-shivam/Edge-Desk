"""Isolated, append-only paper FIX clearing and delivery history."""
from alembic import op
from sqlalchemy import select

from edgedesk.settlement.clearing_schema import books, journal

revision = "0024_paper_clearing"
down_revision = "0023_fix_sessions"
branch_labels = None
depends_on = None


def upgrade():
    books.create(op.get_bind())
    journal.create(op.get_bind())


def downgrade():
    db = op.get_bind()
    if db.execute(select(books.c.epoch).limit(1)).first():
        raise RuntimeError("Archive and remove paper clearing books before downgrade.")
    journal.drop(db)
    books.drop(db)
