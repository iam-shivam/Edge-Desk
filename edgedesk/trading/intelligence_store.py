"""Account-scoped paper studies, resumable work and evidence-preserving reviews."""
from datetime import datetime, timezone
import logging
from threading import Event, Thread
import time
from uuid import uuid4

from sqlalchemy import MetaData, Table, func, select

from edgedesk.settlement import posttrade
from edgedesk.trading import impact_lab, paper_store, surveillance
from edgedesk.trading.paper_store import Conflict, transaction

log = logging.getLogger("uvicorn.error")


class Intelligence:
    def __init__(self, hub):
        self.hub = hub
        self.book = hub.store
        self.engine = self.book.engine
        self.account = self.book.source
        self.stop = Event()
        self.wake = Event()
        self.thread = None
        self.error = None

    def start(self):
        metadata = MetaData()
        with transaction(self.engine, False) as db:
            self.runs, self.cases, self.actions, self.scans = [
                Table("edge_" + name, metadata, autoload_with=db, resolve_fks=False)
                for name in ("impact_runs", "surveillance_cases", "surveillance_actions",
                             "surveillance_scans")]
        self.stop.clear()
        self.thread = Thread(target=self._worker, name="paper-intelligence", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join()

    def _worker(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.scan()
                self.error = None
            except Exception:
                self.error = "Scan incomplete. Check account reconciliation and database availability."
                log.exception("Paper surveillance scan deferred")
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
        s, b = self.scans, self.book
        with transaction(self.engine, False) as db:
            if b.dialect == "postgresql":
                db.execution_options(isolation_level="REPEATABLE READ")
            scanned = db.execute(self.read(s)).mappings().first()
            revision = db.scalar(select(b.accounts.c.revision).where(self.scope(b.accounts)))
            if scanned and scanned["revision"] == revision and scanned["version"] == surveillance.VERSION:
                return
            row = b._row(db, False)
            events = db.execute(self.read(b.events).order_by(b.events.c.revision)).mappings().all()
            postings = db.execute(self.read(b.postings).order_by(b.postings.c.id)).mappings().all()
        # Replay and detector CPU work must never run under the OMS write lock.
        paper = posttrade.replay(row, events, postings,
            lambda state, cmd, at: paper_store.execute(state, cmd, at, b.scanner))
        if not paper["audit"]["ok"]:
            raise ValueError("Paper account failed verification.")
        alerts = surveillance.detect(events, paper["fills"])
        with transaction(self.engine) as db:
            b._row(db, True)
            current = db.execute(self.read(s)).mappings().first()
            if current and current["version"] == surveillance.VERSION and current["revision"] >= revision:
                return
            if alerts:
                known = set(db.scalars(select(self.cases.c.id).where(self.scope(self.cases))))
                new = [dict(alert, account=self.account) for alert in alerts if alert["id"] not in known]
                if new:
                    db.execute(self.cases.insert(), new)
            values = dict(revision=revision, at=b.clock().isoformat(), version=surveillance.VERSION)
            if current:
                db.execute(s.update().where(self.scope(s)).values(**values))
            else:
                db.execute(s.insert().values(account=self.account, **values))

    def inbox(self, status=None, offset=0):
        t, a = self.cases, self.actions
        with transaction(self.engine, False) as db:
            if self.book.dialect == "postgresql":
                db.execution_options(isolation_level="REPEATABLE READ")
            scan = db.execute(self.read(self.scans)).mappings().first()
            counts = dict(db.execute(select(t.c.status, func.count()).where(
                self.scope(t)).group_by(t.c.status)).all())
            q = self.read(t)
            if status:
                q = q.where(t.c.status == status)
            items = db.execute(q.order_by(t.c.revision.desc(), t.c.id).limit(25)
                               .offset(offset)).mappings().all()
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
                    error=self.error, rules=surveillance.RULES, transitions=surveillance.TRANSITIONS)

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
            return dict(replayed=False, version=change["version"])
