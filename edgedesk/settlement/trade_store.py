"""Account-scoped trade comparisons. Nothing here posts to the financial ledger."""
import logging
import re
from threading import Event, Thread

from sqlalchemy import MetaData, Table, func, select
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.accounts.team_access import BOOK, CONTROL, SETTLE
from edgedesk.market.research import IST
from edgedesk.settlement import charges, posttrade, trade_match, trade_report
from edgedesk.settlement.case_store import _digest
from edgedesk.trading.paper_store import Conflict, transaction


log = logging.getLogger("uvicorn.error")
SYNC_LIMIT = 100
MAX_QUEUED = 4
HISTORY = ("id", "trade_date", "created", "actor", "status", "message", "summary",
           "case_id", "settings_version")


class TradeStore:
    def __init__(self, book, settlement, cases=None):
        self.book, self.settlement, self.cases = book, settlement, cases
        self.source, self.engine = book.source, book.engine
        if cases and (cases.book is not book or cases.settlement is not settlement):
            raise ValueError("Trade reconciliation requires the same paper account.")
        self.identity = cases.identity if cases else None

    def start(self):
        with transaction(self.engine, False) as db:
            meta = MetaData()
            self.settings = Table("edge_charge_settings", meta, autoload_with=db)
            self.batches = Table("edge_trade_batches", meta, autoload_with=db)
            self.requests = Table("edge_trade_requests", meta, autoload_with=db)
            b = self.batches.c
            self.resume = db.scalar(select(b.id).where(
                b.account == self.source, b.status == "queued").limit(1)) is not None

    def _write(self):
        # Consistent order: identity realm, user, paper account, then import/case.
        return self.identity._write() if self.identity else transaction(self.engine)

    def _actor(self, db, principal, roles):
        if self.identity:
            return self.identity._require(db, principal, roles)
        return dict(id=0, username="personal", role="admin")

    def _now(self):
        return self.book.clock().astimezone(IST)

    def _snapshot(self, db):
        paper = self.settlement._paper(db, self.book)
        _, history, _ = self.settlement._history(db)
        return posttrade.report(paper, self.source, self._now().date().isoformat(), history)

    def _rates(self, db):
        c = self.settings.c
        row = db.execute(select(c.version, c.settings).where(c.account == self.source)
                         .order_by(c.version.desc()).limit(1)).first()
        return (row.version, row.settings) if row else (0, charges.presets()["delivery"])

    def _view(self, db, actor, report, day):
        day = day or report["today"]
        fills = trade_report.executions(report, day)
        version, rates = self._rates(db)
        costs = charges.calculate(fills, rates)
        b = self.batches.c
        history = select(*(b[k] for k in HISTORY)).where(b.account == self.source).order_by(b.id.desc())
        return dict(trade_date=day, today=report["today"], revision=report["revision"],
                    version=report["version"], team=bool(self.identity),
                    can_import=actor["role"] in SETTLE, can_configure=actor["role"] in CONTROL,
                    presets=charges.presets(), labels=charges.labels(), settings=rates,
                    settings_version=version, charges=costs, csv_template=trade_match.export(fills, costs),
                    history=[dict(item) for item in db.execute(history.limit(50)).mappings()])

    def listing(self, principal, day=None):
        with transaction(self.engine, False) as db:
            actor = self._actor(db, principal, BOOK)
            return self._view(db, actor, self._snapshot(db), day)

    def _lookup(self, db, batch_id):
        b = self.batches.c
        row = db.execute(select(self.batches).where(b.account == self.source, b.id == batch_id)).mappings().first()
        if not row:
            raise LookupError("Trade batch unavailable.")
        return row

    def _detail(self, db, batch_id, replayed=False):
        row = self._lookup(db, batch_id)
        result = {k:row[k] for k in (*HISTORY, "revision", "version", "settings")}
        return dict(result, **(row["report"] or {}), replayed=replayed)

    def detail(self, principal, batch_id):
        with transaction(self.engine, False) as db:
            self._actor(db, principal, BOOK)
            return self._detail(db, batch_id)

    def _check(self, db, report, body):
        version, rates = self._rates(db)
        if body["settings_version"] != version:
            raise Conflict("Charge settings changed. Refresh before continuing.")
        if any(body[k] != report[k] for k in ("revision", "version")):
            raise Conflict("The paper book changed. Refresh before comparing trades.")
        return rates

    def preview(self, principal, body):
        day = body["trade_date"]
        rows = trade_match.parse(body["csv_text"], day)
        with transaction(self.engine, False) as db:
            self._actor(db, principal, SETTLE)
            report = self._snapshot(db)
            self._check(db, report, body)
            fills = trade_report.executions(report, day)
        return dict(trade_report.evaluate(fills, rows, body["settings"]), trade_date=day,
                    settings=body["settings"], settings_version=body["settings_version"],
                    id=None, case_id=None, status="preview", replayed=False)

    def command(self, principal, key, action, body):
        if action not in ("settings", "import") or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise ValueError("Use a valid command and idempotency key.")
        rates = charges.validate(body["settings"])
        day = body.get("trade_date")
        rows = trade_match.parse(body["csv_text"], day) if action == "import" else None
        fingerprint = _digest([action, {k:v for k,v in body.items() if k != "csv_text"}, rows])
        with self._write() as db:
            actor = self._actor(db, principal, CONTROL if action == "settings" else SETTLE)
            report = self._snapshot(db)
            r = self.requests.c
            prior = db.execute(select(self.requests).where(r.account == self.source,
                r.actor_id == actor["id"], r.request_key == key)).mappings().first()
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise Conflict("Request key already used with different instructions.")
                if prior["batch_id"]:
                    return self._detail(db, prior["batch_id"], True)
                return dict(self._view(db, actor, report, day), replayed=True)
            batch_id, duplicate = None, False
            if action == "settings":
                version, _ = self._rates(db)
                if body["settings_version"] != version:
                    raise Conflict("A newer charge schedule exists. Refresh before editing.")
                db.execute(self.settings.insert().values(account=self.source, version=version+1,
                    actor=actor["username"], created=self._now().isoformat(), settings=rates))
            else:
                if rates != self._check(db, report, body):
                    raise Conflict("Save the schedule or restore the saved rates before importing.")
                fills = trade_report.executions(report, day)
                batch_id, duplicate = self._enqueue(db, actor, report, body, fills, rows)
            db.execute(self.requests.insert().values(account=self.source, actor_id=actor["id"],
                request_key=key, fingerprint=fingerprint, batch_id=batch_id))
            if batch_id:
                return self._detail(db, batch_id, duplicate)
            return dict(self._view(db, actor, report, day), replayed=False)

    def _enqueue(self, db, actor, report, body, fills, rows):
        day = body["trade_date"]
        version = body["settings_version"]
        digest = _digest([day, version, body["settings"], fills, rows])
        b = self.batches.c
        scope = b.account == self.source
        prior = db.scalar(select(b.id).where(scope, b.digest == digest))
        if prior is not None:
            return prior, True
        if len(fills) > trade_match.MAX_ROWS:
            raise ValueError("Too many paper fills for one tradebook.")
        queued = max(len(rows), len(fills)) > SYNC_LIMIT
        if queued and db.scalar(select(func.count(b.id)).where(scope, b.status == "queued")) >= MAX_QUEUED:
            raise Conflict("Four trade imports are pending. Wait for one to finish.")
        result = db.execute(self.batches.insert().values(account=self.source, trade_date=day,
            created=self._now().isoformat(), actor_id=actor["id"], actor=actor["username"],
            revision=report["revision"], version=report["version"], settings_version=version,
            settings=body["settings"], digest=digest, status="queued", message="Waiting for comparison.",
            pending=rows if queued else None))
        batch_id = result.inserted_primary_key[0]
        if not queued:
            self._complete(db, actor, self._lookup(db, batch_id), fills, rows)
        return batch_id, False

    def _complete(self, db, actor, batch, fills, rows):
        result = trade_report.evaluate(fills, rows, batch["settings"])
        summary = result.pop("summary")
        case_id = None
        if self.cases and summary["exceptions"]:
            case_id = self.cases.open_trade(db, actor, batch, result, self._now().isoformat())
        b = self.batches.c
        db.execute(self.batches.update().where(b.account == self.source, b.id == batch["id"]).values(
            status="completed", case_id=case_id, summary=summary, report=result,
            pending=None, message="Trade comparison complete."))

    def process_one(self):
        # The claim, case and result are one short SQL transaction. A process
        # crash rolls the whole attempt back to queued for the next worker.
        b = self.batches.c
        pending = select(b.id, b.actor_id).where(
            b.account == self.source, b.status == "queued").order_by(b.id).limit(1)
        with transaction(self.engine, False) as db:
            if not db.execute(pending).first():
                return False
        with self._write() as db:
            job = db.execute(pending).first()
            if not job:
                return False
            actor = self.identity.actor(db, job.actor_id) if self.identity else self._actor(db, None, SETTLE)
            self.book._row(db, True)
            batch = self._lookup(db, job.id)
            if batch["status"] != "queued":
                return False
            try:
                if not actor or actor["role"] not in SETTLE or actor["username"] != batch["actor"]:
                    raise Conflict("The importing user no longer has access.")
                fills = trade_report.executions(self._snapshot(db), batch["trade_date"])
                rows = batch["pending"]
                if batch["digest"] != _digest([batch["trade_date"], batch["settings_version"],
                                                batch["settings"], fills, rows]):
                    raise Conflict("The executions changed. Refresh and submit a new import.")
                with db.begin_nested():
                    self._complete(db, actor, batch, fills, rows)
            except (Conflict, ValueError) as exc:
                message = str(exc) if isinstance(exc, Conflict) else "Comparison failed. Check the tradebook."
                db.execute(self.batches.update().where(b.account == self.source, b.id == job.id).values(
                    status="failed", message=message[:200], pending=None, digest=None))
            return True


class TradeWorker:
    """Local SQL queue, independently recoverable without a broker or Redis."""
    def __init__(self, store):
        self.store = store
        self.ready, self.stopping = Event(), Event()

    def start(self):
        self.stopping.clear()
        if self.store.resume:
            self.ready.set()
        self.thread = Thread(target=self._poll, name="edge-trade-import", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.ready.set()
        # Release the database connection before the host disposes its pool.
        self.thread.join()

    def _poll(self):
        while not self.stopping.is_set():
            # Most accounts have no pending jobs. The startup probe reuses the
            # schema connection, and successful enqueues signal this worker.
            self.ready.wait(20)
            self.ready.clear()
            try:
                while not self.stopping.is_set() and self.store.process_one():
                    pass
            except SQLAlchemyError:
                log.warning("Trade import storage unavailable. Will retry.")
