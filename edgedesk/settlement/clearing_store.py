"""Transactional clearing subscriber and replay. Always lock the FIX owner first."""
from datetime import datetime, timezone
from hashlib import sha256
import json

from sqlalchemy import select

from edgedesk.settlement import accounting_journal, lifecycle_outbox
from edgedesk.settlement.clearing import Clearing, Inconsistent, decode, add, OPENING
from edgedesk.settlement.clearing_schema import books, journal
from edgedesk.trading import fix_store, oms_core
from edgedesk.trading.paper_store import transaction


class Conflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


class Stream:
    def __init__(self, db, account, owner, epoch):
        self.scope = dict(account=account, owner=owner, epoch=epoch)
        self.revision = 0
        self.digest = ""
        self.engine = Clearing()
        self.requests = {}
        self.new = []
        head = db.execute(select(books).filter_by(**self.scope)).mappings().first()
        self.exists = head is not None
        if not head:
            return
        history = select(journal).filter_by(**self.scope).order_by(journal.c.revision)
        try:
            for row in db.execute(history).mappings():
                receipt = self.record(row["request_id"], row["event"], row["created"], saved=True)
                if row["revision"] != self.revision or row["receipt"] != receipt:
                    raise Inconsistent("Clearing event or receipt differs on replay.")
            if (self.revision, self.digest, len(self.engine.executions)) != (
                    head["revision"], head["digest"], head["cursor"]):
                raise Inconsistent("Clearing checkpoint and journal differ.")
        except (TypeError, KeyError, ValueError, IndexError, OverflowError) as exc:
            raise Inconsistent("Cannot verify clearing history.") from exc

    def record(self, key, event, created, *, saved=False):
        receipt = self.engine.apply(event)
        self.revision += 1
        entry = dict(**self.scope, revision=self.revision, event=event, request_id=key,
                     receipt=receipt, created=created)
        body = json.dumps([self.digest, entry], allow_nan=False, sort_keys=True, separators=(",", ":"))
        self.digest = sha256(body.encode("utf8")).hexdigest()
        self.requests[key] = (event, receipt)
        if not saved:
            self.new.append(entry)
        return receipt

    def capture(self, session):
        """Import only the verified venue feed. Existing rows must match its entire prefix."""
        cursor = len(self.engine.executions)
        frames, matches = session.copies, session.broker.matches
        if cursor > len(frames) or len(frames) != len(matches) or session.observer.conflicts:
            raise Inconsistent("Missing or conflicting drop copy.")
        for seq, frame in enumerate(frames, 1):
            event = decode(frame, seq, matches)
            key = "fix:" + event["execution"]
            if seq <= cursor:
                if key not in self.requests or self.requests[key][0] != event:
                    raise Inconsistent("Cleared trade differs from drop copy.")
            else:
                self.record(key, event, now())

    def flush(self, db):
        if not self.new:
            return
        values = dict(revision=self.revision, digest=self.digest, cursor=len(self.engine.executions),
                      updated=self.new[-1]["created"])
        if self.exists:
            db.execute(books.update().filter_by(**self.scope).values(**values))
        else:
            db.execute(books.insert().values(**self.scope, **values))
        db.execute(journal.insert(), self.new)
        published = lifecycle_outbox.cleared(db, self.scope, self.new, self.engine.batches)
        self.new.clear()
        self.exists = True
        return published


def publish(db, scope, epoch, session):
    """Part of the FIX commit, including the outgoing epoch on reset. No separate worker."""
    published = lifecycle_outbox.broker(db, dict(account=scope[0], owner=scope[1], epoch=epoch), session.broker)
    if session.copies:
        account, owner = scope
        cursor = db.scalar(select(books.c.cursor).filter_by(account=account, owner=owner, epoch=epoch))
        if cursor != len(session.copies):
            try:
                stream = Stream(db, account, owner, epoch)
                stream.capture(session)
                published = stream.flush(db) or published
            except (TypeError, KeyError, ValueError, OverflowError) as exc:
                raise fix_store.Damaged("Cannot commit paper clearing events.") from exc
    # Record the boundary once, after both the broker and any drop copies are published.
    accounting_journal.record(db, published)


def run(engine, account, owner, epoch=None, command=None, key=None, preview=False):
    """Read, preview or post a command. Previews and legacy reads never write."""
    write = command is not None and not preview
    with transaction(engine, write) as db:
        stmt = select(fix_store.sessions).filter_by(account=account, owner=owner)
        if db.dialect.name == "postgresql":
            stmt = stmt.with_for_update(read=not write)
        row = db.execute(stmt).mappings().first()
        book = fix_store.Book.load(db, (account, owner), row) if row else None
        current = book.epoch if book else None
        selected = epoch or current
        archived = selected != current
        archives = [dict(r) for r in db.execute(select(books.c.epoch, books.c.cursor, books.c.updated)
                    .filter_by(account=account, owner=owner).where(books.c.epoch != current)
                    .order_by(books.c.updated.desc())).mappings()]
        if archived and not any(r["epoch"] == selected for r in archives):
            raise Conflict("Unknown clearing session. Refresh and select an available book.")
        stream = Stream(db, account, owner, selected)
        blocked = False
        if book and not archived:
            stream.capture(book.session)
            blocked = bool(book.session.snapshot()["drop_copy"]["differences"])
        replayed, receipt = False, None
        if command is not None:
            request_id = "cmd:" + key
            prior = stream.requests.get(request_id)
            if prior and not preview:
                if prior[0] != command:
                    raise Conflict("Use a new idempotency key for a different instruction.")
                replayed, receipt = True, prior[1]
            else:
                if command["expected"] != stream.revision or command["archived"] != archived:
                    raise Conflict("Clearing has changed. Refresh and review the updated obligations.")
                if blocked:
                    raise Conflict("Resolve the FIX reconciliation differences before clearing.")
                receipt = stream.record(request_id, command, now())
        today = datetime.now(oms_core.IST).date().isoformat()
        report = stream.engine.report(today)
        if book and not archived:
            state = book.session.broker.state
            balances = {s: v["qty"] for s, v in state["positions"].items()}
            balances["INR"] = oms_core.view(state)["summary"]["cash"] - OPENING
            if add(balances) != report["audit"]["effective"]:
                raise Inconsistent("Clearing differs from the simulated broker.")
        if write:
            accounting_journal.record(db, stream.flush(db))
        return dict(mode="paper", epoch=selected, archived=archived, archives=archives, blocked=blocked,
                    revision=stream.revision, receipt=receipt, replayed=replayed, preview=preview, **report)
