"""Paper margin, collateral and persistent margin call deadlines."""
from alembic import op
from sqlalchemy import select

from edgedesk.risk.margin_schema import books, journal

revision = "0025_margin_collateral"
down_revision = "0024_paper_clearing"
branch_labels = None
depends_on = None


def upgrade():
    books.create(op.get_bind())
    journal.create(op.get_bind())


def downgrade():
    db = op.get_bind()
    if db.execute(select(books.c.owner).limit(1)).first():
        raise RuntimeError("Archive and remove paper margin histories before downgrade.")
    journal.drop(db)
    books.drop(db)
