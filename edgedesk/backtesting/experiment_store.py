"""Durable research jobs. Only a current lease may publish a fold or a report."""
from dataclasses import dataclass
from datetime import datetime
import logging
from threading import Event, Thread
import time
from uuid import uuid4

from sqlalchemy import MetaData, Table, select

from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.market.research import IST
from edgedesk.backtesting import walkforward
from edgedesk.backtesting.walkforward import digest

log = logging.getLogger("uvicorn.error")
PENDING = ("queued", "running", "retry")
PUBLIC = ("id", "name", "digest", "version", "parent_id", "config", "first_day", "last_day",
          "days", "completed", "total", "status", "attempts", "recoveries", "created", "started",
          "updated", "summary", "error", "report_digest")


def _present(row):
    result = dict(row)
    for key in ("created", "started", "updated"):
        if result[key] is not None:
            result[key] = datetime.fromtimestamp(result[key], IST).isoformat(timespec="milliseconds")
    return result


@dataclass(frozen=True)
class Claim:
    id: int
    token: str
    streak: int
    total: int
    digest: str


class LostLease(Exception):
    """The job was cancelled, reclaimed or its lease expired."""


class ExperimentStore:
    def __init__(self, engine, source, *, clock=time.time, lease_seconds=60, max_attempts=3, retry_seconds=1):
        if lease_seconds <= 0 or not 1 <= max_attempts <= 20 or retry_seconds < 0:
            raise ValueError("Invalid experiment worker timing or attempt limit.")
        self.engine, self.source, self.clock = engine, source, clock
        self.quota = None
        self.lease, self.limit, self.delay = lease_seconds, max_attempts, retry_seconds

    def start(self):
        meta = MetaData()
        with transaction(self.engine, False) as db:
            self.accounts = Table("edge_paper_accounts", meta, autoload_with=db)
            self.inputs, self.runs, self.receipts = [
                Table("edge_experiment_" + name, meta, autoload_with=db)
                for name in ("inputs", "runs", "receipts")]

    def _run(self, run_id):
        r = self.runs.c
        return (r.account == self.source) & (r.id == run_id)

    def recent(self):
        r = self.runs.c
        # The catalog excludes raw bars, leases, request keys and full execution lists.
        query = select(*(r[k] for k in PUBLIC)).where(r.account == self.source).order_by(r.id.desc()).limit(50)
        with transaction(self.engine, False) as db:
            return [_present(row) for row in db.execute(query).mappings()]

    def detail(self, run_id):
        r = self.runs.c
        query = select(*(r[k] for k in PUBLIC), r.report).where(self._run(run_id))
        with transaction(self.engine, False) as db:
            row = db.execute(query).mappings().first()
        if not row:
            raise LookupError("Experiment not found.")
        self._verify_report(row.report, row.report_digest)
        return _present(row)

    @staticmethod
    def _verify_report(report, expected):
        actual = None if report is None else digest(report)
        if expected != actual:
            raise Conflict("Stored experiment report failed its integrity check.")

    def _receipt(self, db, key, intent):
        c = self.receipts.c
        row = db.execute(select(c.fingerprint, c.run_id).where(
            c.account == self.source, c.request_key == key)).first()
        if not row:
            return None
        if row.fingerprint != digest(intent):
            raise Conflict("Idempotency key already used for a different experiment command.")
        return {"id": row.run_id}

    def _command(self, key, intent, apply):
        # Serialize client commands per paper account. Workers only lock individual jobs.
        with transaction(self.engine) as db:
            a = self.accounts.c
            db.execute(select(a.account).where(a.account == self.source).with_for_update()).one()
            receipt = self._receipt(db, key, intent)
            if receipt:
                return receipt
            run_id = apply(db)
            db.execute(self.receipts.insert().values(account=self.source, request_key=key,
                       fingerprint=digest(intent), run_id=run_id))
            return {"id": run_id}

    def _insert(self, db, fields):
        if self.quota is not None:
            self.quota.admit(db, "experiment", source=self.source)
        now = self.clock()
        saved = db.execute(self.runs.insert().values(**fields, account=self.source, created=now,
                                                   updated=now, due_at=now, status="queued"))
        return saved.inserted_primary_key[0]

    def enqueue(self, key, name, config, snapshot):
        """Read the current tape exactly once on a fresh request, outside the SQL write lock."""
        intent = dict(action="new", name=name, config=config)
        with transaction(self.engine, False) as db:
            receipt = self._receipt(db, key, intent)
            if receipt:
                return receipt
        sessions = snapshot()
        dates = sorted(set.intersection(*(set(sessions.get(s, {})) for s in config["symbols"])))
        folds = (len(dates) - config["train"]) // config["test"]
        if folds < 1:
            raise ValueError(f"Only {len(dates)} common complete sessions. Shorten the windows or change stocks.")
        payload = dict(version=walkforward.VERSION, config=config, sessions={
            s: {d: sessions[s][d] for d in dates} for s in config["symbols"]})
        fingerprint = digest(payload)

        def create(db):
            i = self.inputs.c
            exists = db.execute(select(i.digest).where(i.account == self.source,
                                                        i.digest == fingerprint)).first()
            if not exists:
                db.execute(self.inputs.insert().values(account=self.source, digest=fingerprint, payload=payload))
            return self._insert(db, dict(name=name, digest=fingerprint, config=config,
                                        version=walkforward.VERSION, days=len(dates), first_day=dates[0],
                                        last_day=dates[-1], total=folds))
        return self._command(key, intent, create)

    def control(self, key, run_id, action):
        def apply(db):
            r = self.runs.c
            fields = ("name", "config", "digest", "version", "first_day", "last_day", "days", "total")
            row = db.execute(select(r.status, *(r[k] for k in fields)).where(
                self._run(run_id)).with_for_update()).mappings().first()
            if not row:
                raise LookupError("Experiment not found.")
            if action == "rerun":
                if row.version != walkforward.VERSION:
                    raise Conflict("The stored version requires its original experiment engine.")
                return self._insert(db, dict(parent_id=run_id, **{k:row[k] for k in fields}))
            now = self.clock()
            if action == "cancel" and row.status in PENDING:
                values = dict(status="cancelled")
            elif action == "retry" and row.status in ("failed", "cancelled"):
                if self.quota is not None:
                    self.quota.admit(db, "experiment", retry=True, source=self.source)
                values = dict(status="queued", streak=0)
            else:
                raise Conflict("Experiment state changed. Refresh before trying this action again.")
            db.execute(self.runs.update().where(self._run(run_id)).values(
                **values, token=None, updated=now, due_at=now, error=None))
            return run_id
        return self._command(key, dict(action=action, id=run_id), apply)

    def claim(self):
        """Lease a due run. PostgreSQL workers skip busy rows, SQLite holds a short write lock."""
        r = self.runs.c
        with transaction(self.engine) as db:
            now = self.clock()
            query = select(r.id, r.digest, r.total, r.streak, r.status, r.started).where(
                r.account == self.source, r.status.in_(PENDING), r.due_at <= now
            ).order_by(r.due_at, r.id).limit(1).with_for_update(skip_locked=True)
            while (row := db.execute(query).first()) is not None:
                update = self.runs.update().where(self._run(row.id)).values(
                    updated=now, recoveries=r.recoveries + int(row.status == "running"))
                if row.streak >= self.limit:
                    db.execute(update.values(status="failed", token=None, error="Worker attempt limit reached."))
                    continue
                token = uuid4().hex
                db.execute(update.values(status="running", token=token, error=None, due_at=now+self.lease,
                    started=now if row.started is None else row.started, attempts=r.attempts+1, streak=row.streak+1))
                return Claim(row.id, token, row.streak+1, row.total, row.digest)
        return None

    def _owns(self, claim, now):
        r = self.runs.c
        return self._run(claim.id) & (r.status == "running") & (r.token == claim.token) & (r.due_at > now)

    def load(self, claim):
        i, r = self.inputs.c, self.runs.c
        with transaction(self.engine, False) as db:
            row = db.execute(select(i.payload, r.report, r.report_digest).select_from(
                self.runs.join(self.inputs)).where(self._owns(claim, self.clock()))).first()
        if not row:
            raise LostLease()
        if digest(row.payload) != claim.digest or row.payload.get("version") != walkforward.VERSION:
            raise Conflict("Frozen inputs or experiment version changed.")
        self._verify_report(row.report, row.report_digest)
        return row.payload, row.report

    def _publish(self, claim, values, delay=0):
        with transaction(self.engine) as db:
            now = self.clock()
            updated = db.execute(self.runs.update().where(self._owns(claim, now)).values(
                **values, updated=now, due_at=now + delay))
            if updated.rowcount != 1:
                raise LostLease()

    def record(self, claim, result, *, final=False):
        completed = len(result["folds"])
        if (not 1 <= completed <= claim.total or result["total_folds"] != claim.total or
                final and completed != claim.total):
            raise ValueError("Invalid fold count.")
        values = dict(completed=completed, report=result, summary=result["summary"], report_digest=digest(result))
        if final:
            values.update(status="completed", token=None)
        self._publish(claim, values, 0 if final else self.lease)

    def fail(self, claim, *, invalid=False):
        if invalid or claim.streak >= self.limit:
            message = ("Frozen data, engine version or report failed validation." if invalid
                       else "Calculation failed. Retry from the last completed fold.")
            self._publish(claim, dict(token=None, status="failed", error=message))
        else:
            self._publish(claim, dict(token=None, status="retry", error="Calculation interrupted. Retry scheduled."),
                          self.delay * 2**(claim.streak-1))


class ExperimentWorker:
    """Compute outside SQL. Every persisted fold renews ownership or stops a stale worker."""
    def __init__(self, store, calculate=walkforward.calculate):
        self.store, self.calculate = store, calculate
        self.stopping, self.signal = Event(), Event()
        self.thread = None

    def run_once(self):
        job = self.store.claim()
        if job is None:
            return False

        def progress(partial):
            self.store.record(job, partial)
            if self.stopping.is_set():
                self.store._publish(job, dict(status="queued", token=None, streak=0))
                raise LostLease()

        try:
            try:
                payload, checkpoint = self.store.load(job)
                report = self.calculate(payload, checkpoint=checkpoint, progress=progress)
                self.store.record(job, report, final=True)
            except LostLease:
                raise
            except Conflict:
                self.store.fail(job, invalid=True)
            except Exception:
                # Keep exception details and raw market data out of job status and logs.
                self.store.fail(job)
        except LostLease:
            pass
        return True

    def _run(self):
        while not self.stopping.is_set():
            self.signal.clear()
            try:
                if self.run_once():
                    continue
            except Exception:
                log.warning("Experiment worker deferred a job. Retrying from storage.")
            self.signal.wait(1)

    def is_alive(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self):
        if not self.is_alive():
            self.stopping.clear()
            self.thread = Thread(target=self._run, name="edge-experiments", daemon=True)
            self.thread.start()

    def wake(self):
        self.signal.set()

    def stop(self):
        self.stopping.set()
        self.wake()
        if self.thread:
            self.thread.join(timeout=6)

    close = stop
