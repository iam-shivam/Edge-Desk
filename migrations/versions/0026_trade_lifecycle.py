"""Durable paper lifecycle outbox, projections and recovery decisions."""
from alembic import op
from sqlalchemy import select

from edgedesk.settlement import clearing_schema, clearing_store, lifecycle_outbox as outbox
from edgedesk.settlement.lifecycle_schema import heads, events, controls, SCOPE
from edgedesk.trading import fix_store

revision = "0026_trade_lifecycle"
down_revision = "0025_margin_collateral"
branch_labels = None
depends_on = None


def upgrade():
    db = op.get_bind()
    for table in (heads, events, controls):
        table.create(db)
    # Populate the new outbox only. Do not re-submit commands or touch original journal rows.
    for row in db.execute(select(clearing_schema.books).filter_by(account="demo")).mappings().all():
        scope = {k:row[k] for k in SCOPE}
        stream = clearing_store.Stream(db, **scope)
        journal = clearing_schema.journal
        entries = db.execute(select(journal).filter_by(**scope).order_by(journal.c.revision)).mappings().all()
        outbox.cleared(db, scope, entries, stream.engine.batches)
    for row in db.execute(select(fix_store.sessions).filter_by(account="demo")).mappings().all():
        book = fix_store.Book.load(db, (row["account"],row["owner"]), row)
        scope = dict(account=row["account"], owner=row["owner"], epoch=book.epoch)
        outbox.broker(db, scope, book.session.broker)
        # An untouched 0023 session may not have materialized its clearing journal yet.
        stream = clearing_store.Stream(db, **scope)
        stream.capture(book.session)
        outbox.cleared(db, scope, stream.new, stream.engine.batches)


def downgrade():
    db = op.get_bind()
    if db.execute(select(heads.c.owner).limit(1)).first():
        raise RuntimeError("Archive the paper trade lifecycle first.")
    for table in (controls, events, heads):
        table.drop(db)
