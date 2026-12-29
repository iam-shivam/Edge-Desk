"""Account-scoped paper studies, resumable work and evidence-preserving reviews."""
from datetime import datetime, timezone
import logging
from threading import Event, Thread
import time
from uuid import uuid4

from sqlalchemy import MetaData, Table, func, select

from edgedesk.trading import impact_lab, surveillance
from edgedesk.trading.surveillance_engine import Monitor
from edgedesk.trading.paper_store import Conflict, transaction

log = logging.getLogger("uvicorn.error")


def case_page(cases, account, status=None, offset=0):
    c = cases.c
    query = select(cases).where(c.account == account)
    if status:
        query = query.where(c.status == status)
    return query.order_by(c.revision.desc(), c.id).limit(25).offset(offset)


class Intelligence:
    def __init__(self, hub):
        self.hub = hub
        self.book = hub.store
        self.engine = self.book.engine
        self.account = self.book.source
        self.stop = Event()
        self.wake = Event()
        self.thread = None
        self.monitor = Monitor(self)
        self.listener = None
        self.error = None

    def start(self):
        metadata = MetaData()
        with transaction(self.engine, False) as db:
            self.runs, self.cases, self.actions, self.scans = [
                Table("edge_" + name, metadata, autoload_with=db, resolve_fks=False)
                for name in ("impact_runs", "surveillance_cases", "surveillance_actions",
                             "surveillance_scans")]
        self.monitor.start()
        self.stop.clear()
        self.listener = Thread(target=self._listen, name="paper-surveillance", daemon=True)
        self.listener.start()
        self.thread = Thread(target=self._worker, name="paper-intelligence", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.book.changed.set()
        if self.listener:
            self.listener.join()
        if self.thread:
            self.thread.join()

    def _listen(self):
        while not self.stop.is_set():
            self.book.changed.clear()
            previous = self.error
            try:
                self.scan()
                self.error = None
            except Exception:
                self.error = "Scan incomplete. Check account reconciliation and database availability."
                if not previous:
                    log.exception("Paper surveillance scan deferred")
            if previous != self.error:
                self.monitor.notify()
            if not self.stop.is_set():
                self.book.changed.wait(1)

    def _worker(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                if not self.stop.is_set() and self.work():
                    continue
            except Exception:
                log.exception("Paper study processing deferred")
            self.wake.wait(3)

    def scope(self, table):
        return table.c.account == self.account

    def read(self, table):
        return select(table).where(self.scope(table))

    def enqueue(self, cfg, key, actor):
        t = self.runs
        with self.hub.lock, transaction(self.engine) as db:
            account = self.book._row(db, True)
            seen = db.execute(self.read(t).where(t.c.intent == key)).mappings().first()
            if seen:
                if seen["config"] != cfg or seen["actor"] != actor:
                    raise Conflict("This key already identifies another experiment.")
                return dict(id=seen["id"], replayed=True)
            count = db.scalar(select(func.count()).select_from(t).where(
                self.scope(t), t.c.status.in_(("queued", "running"))))
            if count >= 4:
                raise Conflict("Four experiments are pending. Wait for a worker to finish.")
            symbol = cfg["symbol"]
            source = impact_lab.freeze(self.hub._frame(db, account, symbol))
            run = uuid4().hex
            db.execute(t.insert().values(account=self.account, id=run, intent=key, actor=actor,
                symbol=symbol, config=cfg, source=source, status="queued", attempts=0,
                at=datetime.now(timezone.utc).isoformat()))
        self.wake.set()
        return dict(id=run, replayed=False)

    def history(self, symbol, run=None):
        t = self.runs
        with transaction(self.engine, False) as db:
            q = self.read(t).where(t.c.symbol == symbol)
            items = db.execute(q.with_only_columns(t.c.id, t.c.at, t.c.status, t.c.config)
                               .order_by(t.c.at.desc()).limit(30)).mappings().all()
            if not items and not run:
                return dict(items=[], run=None)
            current = db.execute(q.where(t.c.id == (run or items[0]["id"]))).mappings().first()
            if not current:
                raise KeyError("Unknown study")
            return dict(items=[dict(i) for i in items],
                        run={k:v for k,v in current.items() if k not in ("account", "intent", "lease")})

    def claim(self):
        t, now = self.runs, int(time.time())
        ready = (t.c.status == "queued") | ((t.c.status == "running") & (t.c.lease <= now))
        q = self.read(t).where(ready).order_by(t.c.at).limit(1)
        with transaction(self.engine, False) as db:
            if not db.execute(q.with_only_columns(t.c.id)).first():
                return
        with transaction(self.engine) as db:
            self.book._row(db, True)
            job = db.execute(q).mappings().first()
            if not job:
                return
            update = t.update().where(self.scope(t), t.c.id == job["id"])
            if job["attempts"] >= 3:
                db.execute(update.values(status="failed", lease=None))
                return
            attempt = job["attempts"] + 1
            db.execute(update.values(status="running", attempts=attempt, lease=now+120))
            return dict(job, attempts=attempt)

    def work(self):
        job = self.claim()
        if not job:
            return False
        try:
            result = impact_lab.simulate(job["source"], job["config"])
            status = "done"
        except Exception:
            log.exception("Isolated paper experiment failed")
            result, status = None, "failed"
        t = self.runs
        # Fence a late completion if another worker recovered this lease.
        with transaction(self.engine) as db:
            db.execute(t.update().where(self.scope(t), t.c.id == job["id"],
                t.c.status == "running", t.c.attempts == job["attempts"]).values(
                status=status, result=result, lease=None))
        return True

    def scan(self):
        return self.monitor.scan()

    def inbox(self, status=None, offset=0):
        t, a = self.cases, self.actions
        with transaction(self.engine, False) as db:
            if self.book.dialect == "postgresql":
                db.execution_options(isolation_level="REPEATABLE READ")
            scan = db.execute(self.read(self.scans)).mappings().first()
            policy = self.monitor.current_policy(db)
            counts = dict(db.execute(select(t.c.status, func.count()).where(
                self.scope(t)).group_by(t.c.status)).all())
            items = db.execute(case_page(t, self.account, status, offset)).mappings().all()
            items = {r["id"]:dict(r, history=[]) for r in items}
            if items:
                for r in db.execute(self.read(a).where(a.c.case_id.in_(items.keys()))
                                    .order_by(a.c.version)).mappings():
                    items[r["case_id"]]["history"].append({k:r[k] for k in
                        ("version", "at", "actor", "status", "note")})
            for item in items.values():
                item.pop("account")
            revision = db.scalar(select(self.book.accounts.c.revision).where(self.scope(self.book.accounts)))
        return dict(items=list(items.values()), counts=counts, revision=revision, offset=offset,
                    through=scan["revision"] if scan else None, at=scan["at"] if scan else None,
                    error=self.error, rules=surveillance.rules_for(policy["config"]),
                    transitions=surveillance.TRANSITIONS)

    def review(self, cmd, key, actor):
        t, a = self.cases, self.actions
        note = cmd["note"].strip()
        if len(note) < 5:
            raise ValueError("Provide a meaningful review note.")
        change = dict(case_id=cmd["case_id"], status=cmd["status"], version=cmd["version"]+1,
                      note=note, actor=actor)
        with transaction(self.engine) as db:
            self.book._row(db, True)
            seen = db.execute(self.read(a).where(a.c.intent == key)).mappings().first()
            if seen:
                if any(seen[k] != v for k, v in change.items()):
                    raise Conflict("This key already identifies another review.")
                return dict(replayed=True, version=seen["version"])
            case = db.execute(self.read(t).where(t.c.id == cmd["case_id"])).mappings().first()
            if not case or case["version"] != cmd["version"]:
                raise Conflict("Unknown or changed case. Refresh the inbox.")
            if cmd["status"] not in surveillance.TRANSITIONS[case["status"]]:
                raise Conflict("Review this signal before choosing a disposition.")
            db.execute(a.insert().values(account=self.account, intent=key,
                                        at=self.book.clock().isoformat(), **change))
            db.execute(t.update().where(self.scope(t), t.c.id == case["id"]).values(
                version=change["version"], status=cmd["status"]))
        self.monitor.notify()
        return dict(replayed=False, version=change["version"])
