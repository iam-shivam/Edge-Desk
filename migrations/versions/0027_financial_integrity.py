"""As-of reporting, paper closes and automatic integrity checks."""
from alembic import op
from sqlalchemy import select
from edgedesk.settlement import accounting_journal
from edgedesk.settlement.accounting_schema import cuts, closes, registry, watch, history, heads

revision = "0027_financial_integrity"
down_revision = "0026_trade_lifecycle"
branch_labels = None
depends_on = None


def upgrade():
    db = op.get_bind()
    for table in (cuts, closes, registry, watch, history):
        table.create(db)
    # Previous receipts included venue timestamps but no trustworthy SQL transaction boundaries.
    old = select(heads).where(heads.c.account == "demo", heads.c.tail > 0)
    for row in db.execute(old).mappings().all():
        accounting_journal.record(db, row, legacy=True)


def downgrade():
    db = op.get_bind()
    if db.execute(select(cuts.c.seq).limit(1)).first():
        raise RuntimeError("Archive financial history before downgrading this paper book.")
    for table in (history, watch, registry, closes, cuts):
        table.drop(db)
