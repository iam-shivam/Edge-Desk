"""Import pre-outbox journals once as read-only history. Never run financial commands."""
from secrets import token_hex

from alembic import op
import sqlalchemy as sa

revision = "0009_event_history"
down_revision = "0008_outbox"
branch_labels = None
depends_on = None


def _batches(db, table, account, column):
    after = -1
    while True:
        rows = db.execute(sa.select(table).where(
            table.c.account == account, column > after).order_by(column).limit(250)).mappings().all()
        if not rows:
            return
        yield rows
        after = rows[-1][column.name]


def upgrade():
    from edgedesk.operations.financial_events import approval, paper, settlement

    db = op.get_bind()
    accounts = db.execute(sa.text("SELECT account FROM edge_paper_accounts ORDER BY account")).scalars().all()
    if not accounts:
        return
    meta = sa.MetaData()
    pa, legs, pt, requests, queue = [sa.Table("edge_" + name, meta, autoload_with=db) for name in (
        "paper_events", "paper_postings", "posttrade_events", "approval_events", "outbox_events")]
    for account in accounts:
        # 0008 and 0009 ship together. Preserve any already-produced events on an intermediate schema.
        existing = set(db.execute(sa.select(queue.c.kind, queue.c.ref).where(queue.c.account == account)).all())
        operations, decisions = {}, {}
        for rows in _batches(db, requests, account, requests.c.sequence):
            for r in rows:
                event, p = r["event"], r["proposal"]
                trace = token_hex(16)
                if r["phase"] == "PROPOSAL":
                    operations[p] = event["operation"]
                    kind = "proposed"
                else:
                    kind = event["status"].lower()
                    if kind == "approved":
                        decisions[f"approval:{p}"] = dict(actor=event["checker"], trace=trace)
                if ("approval." + kind, str(r["sequence"])) not in existing:
                    approval(db, r, operations[p], historical=True, trace=trace)
        for rows in _batches(db, pa, account, pa.c.revision):
            entries = {}
            query = sa.select(legs).where(legs.c.account == account,
                legs.c.revision.between(rows[0]["revision"], rows[-1]["revision"]))
            for leg in db.execute(query).mappings():
                entries.setdefault(leg["revision"], []).append(leg)
            for r in rows:
                rev = r["revision"]
                kind = r["command"]["action"] if rev else "genesis"
                if kind not in {"genesis", "order", "cancel", "tick", "limits", "halt"}:
                    kind = "other"
                if ("paper." + kind, str(rev)) not in existing:
                    paper(db, account, rev, r["intent"], r["at"], r["command"], r["receipt"],
                          r["accepted"], entries.get(rev, []), historical=True, **decisions.get(r["intent"], {}))
        for rows in _batches(db, pt, account, pt.c.version):
            for r in rows:
                kind = r["event"]["kind"].lower()
                if kind in {"bonus", "split", "dividend"}:
                    kind = "action"
                if ("settlement." + kind, str(r["version"])) not in existing:
                    settlement(db, account, r["request_key"], r["event"], historical=True,
                               **decisions.get(r["request_key"], {}))


def downgrade():
    raise RuntimeError("Restore a verified backup to revert history indexing.")
