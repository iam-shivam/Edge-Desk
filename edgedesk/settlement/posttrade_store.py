"""Account-scoped delivery book. One SQL transaction per simulated close."""
from hashlib import sha256
import json
import logging
import os
from threading import Event, Thread

from sqlalchemy import MetaData, Table, select

from edgedesk.operations import financial_events, interlock
from edgedesk.trading import paper_store
from edgedesk.settlement import posttrade
from edgedesk.market.research import IST


log = logging.getLogger("uvicorn.error")


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def _read(db, table, account, order_by):
    query = select(table).where(table.c.account == account).order_by(table.c[order_by])
    return db.execute(query).mappings().all()


class PostTradeStore:
    def __init__(self, engine, source):
        self.engine, self.source = engine, source
        self._stopping = Event()
        self._thread = None
        self._close_policy = None

    def start(self):
        with paper_store.transaction(self.engine, False) as db:
            self.log = Table("edge_posttrade_events", MetaData(), autoload_with=db)

    def start_eod(self, book):
        """Opt-in local audit only. Never submit a settlement or a paper command."""
        if self._close_policy is not None or os.getenv("EDGE_EOD_AUDIT") != "1" or self._thread is not None:
            return
        self._stopping.clear()
        self._thread = Thread(target=self._poll, args=(book,), daemon=True, name="edge-eod-audit")
        self._thread.start()

    def stop_eod(self):
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _poll(self, book):
        complete = None
        while not self._stopping.is_set():
            try:
                now = book.clock().astimezone(IST)
                if now.date() != complete and self.eod_once(book):
                    complete = now.date()
            except Exception:
                # Driver errors can contain connection details. Retry next minute.
                log.warning("Daily paper audit deferred. Check the local settlement book and database.")
            self._stopping.wait(60)

    def eod_once(self, book):
        now = book.clock().astimezone(IST)
        if now.hour < 16 or now.weekday() >= 5:
            return False
        # The colon cannot occur in a user-supplied API request key.
        return self.submit(book, "eod:" + now.date().isoformat(), "eod", {})

    def _history(self, db):
        # Hash chaining detects accidental edits, not privileged database rewrites.
        previous, history, records = "", [], {}
        for i, row in enumerate(_read(db, self.log, self.source, "version"), 1):
            event = row["event"]
            digest = _hash([self.source, previous, row["request_key"], row["fingerprint"], event])
            if (row["digest"] != digest or row["version"] != i or event["version"] != i
                    or row["revision"] != event["revision"]):
                raise paper_store.Conflict("Post-trade history integrity check failed. Check a trusted backup.")
            records[row["request_key"]] = row
            previous = digest
            history.append(event)
        return previous, history, records

    def _paper(self, db, book):
        if book.source != self.source or book.engine is not self.engine:
            raise ValueError("Paper source differs from settlement account.")
        # Use the same lock as the paper OMS. An intervening fill cannot change
        # holdings between reconciliation and the append, including on Postgres.
        row = book._row(db, True)
        events = _read(db, book.events, self.source, "revision")
        postings = _read(db, book.postings, self.source, "id")

        def run(state, command, at):
            return paper_store.execute(state, command, at, book.scanner)

        return posttrade.replay(row, events, postings, run)

    def _eod_enabled(self, db):
        if self._close_policy is None:
            return self._thread is not None
        policy = self._close_policy.c
        flag = db.execute(select(policy.enabled).where(policy.account == self.source)).scalar_one()
        return os.getenv("EDGE_EOD_AUDIT") == "1" if flag is None else flag

    def read(self, book, as_of=None):
        with paper_store.transaction(self.engine, False) as db:
            paper = self._paper(db, book)
            _, history, _ = self._history(db)
            enabled = self._eod_enabled(db)
        return dict(posttrade.report(paper, self.source, book.clock().astimezone(IST).date().isoformat(),
                                     history, as_of), eod_enabled=enabled)

    def submit(self, book, key, op, params):
        with paper_store.transaction(self.engine) as db:
            return self.submit_in(db, book, key, op, params)

    def submit_in(self, db, book, key, op, params, *, preview=False):
        """Use the caller's account transaction. A preview validates without posting."""
        fingerprint = _hash([op, params])
        paper = self._paper(db, book)
        interlock.require_open(db, self.source)
        previous, history, records = self._history(db)
        clock = book.clock().astimezone(IST)
        today = clock.date().isoformat()
        scheduled = op == "eod"
        if scheduled:
            if key in records:
                return True
            if key != "eod:" + today or clock.hour < 16 or clock.weekday() >= 5:
                return False
            current = posttrade.report(paper, self.source, today, history)
            if (current["as_of"] != today or not current["working_day"]
                    or not any(f["trade_date"] == today or f["status"] == "DUE"
                               for f in current["fills"])):
                return False
            op = "audit"
            params = dict(revision=paper["revision"], version=len(history), as_of=today)
        if key in records:
            row = records[key]
            if row["fingerprint"] != fingerprint:
                raise paper_store.Conflict("Request key already used with different instructions.")
            receipt = row["event"]
            current = posttrade.report(paper, self.source, today, history)
            # A retry can reproduce statement detail from the caller's CSV
            # only when it still targets the same settled book. Never log CSV.
            if (op == "statement" and len(history) == receipt["version"]
                    and paper["revision"] == receipt["revision"]):
                current["statement"] = posttrade.change(current, op, params)[1]
            return dict(current, replayed=True, receipt=receipt, eod_enabled=self._eod_enabled(db))
        if params["revision"] != paper["revision"] or params["version"] != len(history):
            raise paper_store.Conflict("Paper account or settlement book changed. Refresh and review.")
        current = posttrade.report(paper, self.source, today, history, params["as_of"])
        if op == "action":
            # Reserve announced benefits so a manual posting cannot duplicate
            # an upcoming payment or count alongside a frozen receivable.
            # Only this operation requires the new action register. Older
            # settlement journals must remain readable during migration.
            c = Table("edge_actions", MetaData(), autoload_with=db, resolve_fks=False).c
            terms = db.scalars(select(c.terms).where(c.account == self.source, c.active_key.is_not(None)))
            if any(t["symbol"] == params["symbol"] and t["kind"] == params["kind"]
                   and params["as_of"] in (t["record_date"], t["payment_date"]) for t in terms):
                raise ValueError("This benefit is managed in Corporate actions.")
        event, statement = posttrade.change(current, op, params)
        event["at"] = clock.isoformat()
        if scheduled:
            event.update(scheduled=True, message="End-of-day audit. " + event["message"])
        result = posttrade.report(paper, self.source, today, history+[event], params["as_of"])
        if not result["audit"]["ok"] and op != "audit":
            raise ValueError("The settlement book could not be reconciled.")
        event.update(snapshot=result["summary"], audit=result["audit"],
                     statement_status=result["statement_status"])
        digest = _hash([self.source, previous, key, fingerprint, event])
        if not preview:
            db.execute(self.log.insert().values(account=self.source, version=event["version"],
                       revision=paper["revision"], request_key=key, fingerprint=fingerprint,
                       digest=digest, event=event))
            financial_events.settlement(db, self.source, key, event)
        if scheduled:
            return True
        return dict(result, replayed=False, receipt=event, statement=statement,
                    eod_enabled=self._eod_enabled(db))
