"""Transactional paper-event consumer. SQL is the source of truth for catch-up."""
from collections import deque
from math import ceil
from threading import Lock
from time import perf_counter
from uuid import uuid4

from sqlalchemy import MetaData, Table, select

from edgedesk.settlement import posttrade
from edgedesk.trading import anomaly, paper_store, surveillance
from edgedesk.trading.exchange_journal import digest
from edgedesk.trading.paper_store import Conflict, transaction


def fingerprint(checkpoint):
    return digest({k: checkpoint[k] for k in ("account", "revision", "snapshot", "windows", "model")})


def active(policies):
    return next((p for p in reversed(policies) if p["status"] == "APPROVED"),
                dict(version=1, config=anomaly.DEFAULTS, effective=1, status="APPROVED"))


class Monitor:
    def __init__(self, service):
        self.service = service
        self.book = service.book
        self.account = service.account
        self.lock = Lock()
        self.times = deque(maxlen=100)
        self.stats = {}
        self.notify()

    def notify(self):
        self.sequence = uuid4().hex

    def start(self):
        metadata = MetaData()
        with transaction(self.book.engine, False) as db:
            self.checkpoints, self.policies, self.intents = [
                Table("edge_surveillance_" + name, metadata, autoload_with=db, resolve_fks=False)
                for name in ("checkpoints", "policies", "intents")]

    def _consistent(self, db):
        if self.book.dialect == "postgresql":
            db.execution_options(isolation_level="REPEATABLE READ")

    def _policies(self, db):
        return [dict(r) for r in db.execute(self.service.read(self.policies)
                .order_by(self.policies.c.version)).mappings()]

    def current_policy(self, db):
        # The latest proposal may still be pending. Replay needs the full history.
        c = self.policies.c
        latest = (self.service.read(self.policies).where(c.status == "APPROVED")
                  .order_by(c.version.desc()).limit(1))
        return active([dict(r) for r in db.execute(latest).mappings()])

    def _revision(self, db):
        a = self.book.accounts
        return db.scalar(select(a.c.revision).where(self.service.scope(a)))

    def _load(self, full):
        b, s, t = self.book, self.service, self.checkpoints
        with transaction(b.engine, False) as db:
            self._consistent(db)
            revision = self._revision(db)
            head = db.execute(select(t.c.revision, t.c.model).where(s.scope(t))).first()
            if head and head.revision > revision:
                raise ValueError("Checkpoint ahead of paper journal.")
            if not full and head and head.model == anomaly.MODEL and head.revision == revision:
                return
            previous = db.execute(s.read(t)).mappings().first() if head else None
            if previous and fingerprint(previous) != previous["digest"]:
                raise ValueError("Invalid surveillance checkpoint.")
            base = previous if previous and previous["model"] == anomaly.MODEL and not full else None
            after = base["revision"] if base else -1
            row = b._row(db, False)
            events = db.execute(s.read(b.events).where(b.events.c.revision > after)
                                .order_by(b.events.c.revision)).mappings().all()
            postings = db.execute(s.read(b.postings).where(b.postings.c.revision > after)
                                  .order_by(b.postings.c.id)).mappings().all()
            policies = [p for p in self._policies(db) if p["status"]=="APPROVED"]
            expected = None
            if full:
                expected = {r["id"]:r for r in db.execute(s.read(s.cases)).mappings()}
        # A disposable SQL copy is mutated by replay. No database locks during computation.
        paper = posttrade.replay(row, events, postings,
            lambda state, cmd, at: paper_store.execute(state, cmd, at, b.scanner), checkpoint=base)
        if not paper["audit"]["ok"]:
            raise ValueError("Paper account failed verification.")
        windows = base["windows"] if base else {}
        alerts = surveillance.detect(events, paper["fills"], state=windows, policies=policies)
        checkpoint = dict(account=self.account, revision=revision, model=anomaly.MODEL,
                          snapshot=row["snapshot"], windows=windows)
        checkpoint["digest"] = fingerprint(checkpoint)
        return previous, checkpoint, alerts, expected, max(0, revision-max(after,0))

    def scan(self):
        with self.lock:
            start = perf_counter()
            batch = self._load(False)
            if not batch:
                return
            previous, cp, alerts, _, size = batch
            s, t = self.service, self.checkpoints
            revision = cp["revision"]
            with transaction(self.book.engine) as db:
                # Multiple processes may replay the same suffix. Only the owner
                # of the original checkpoint can commit new cases and progress.
                self.book._row(db, True)
                current = db.scalar(select(t.c.digest).where(s.scope(t)))
                if current != (previous["digest"] if previous else None):
                    self.book.changed.set()
                    return
                if alerts:
                    ids = {a["id"] for a in alerts}
                    known = set(db.scalars(select(s.cases.c.id).where(s.scope(s.cases),
                        s.cases.c.revision >= min(a["revision"] for a in alerts))))
                    new = [dict(a, account=self.account) for a in alerts if a["id"] not in known]
                    if len(ids) != len(alerts):
                        raise ValueError("Ambiguous case identity.")
                    if new:
                        db.execute(s.cases.insert(), new)
                scans = s.scans
                values = dict(revision=revision, at=self.book.clock().isoformat(), version=surveillance.VERSION)
                if not db.scalar(select(scans.c.account).where(s.scope(scans))):
                    db.execute(scans.insert().values(account=self.account, **values))
                else:
                    db.execute(scans.update().where(s.scope(scans)).values(**values))
                if current is None:
                    db.execute(t.insert().values(**cp))
                else:
                    db.execute(t.update().where(s.scope(t)).values(**cp))
            elapsed = max(.000001, perf_counter()-start)
            if size:
                self.times.append(elapsed*1000)
            self.stats = dict(batch=size, ms=round(elapsed*1000, 2), batches=len(self.times),
                              rate=round(size/elapsed, 1),
                              p95=round(sorted(self.times)[ceil(len(self.times)*.95)-1], 2)
                                  if self.times else None)
            self.notify()

    def audit(self):
        previous, cp, alerts, saved, _ = self._load(True)
        mismatches = set(saved).symmetric_difference(a["id"] for a in alerts)
        for a in alerts:
            old = saved.get(a["id"])
            if not old:
                continue
            # Legacy 0018 cases have the default policy and original wording.
            if "policy" in old["evidence"]:
                same = a["evidence"] == old["evidence"]
            else:
                same = all(a["evidence"][k]==old["evidence"].get(k) for k in ("events","facts"))
            if not same or any(old[k]!=a[k] for k in ("rule","symbol","revision","score","at")):
                mismatches.add(a["id"])
        matching = bool(previous and previous["digest"] == cp["digest"])
        return dict(ok=matching and not mismatches, checkpoint=matching, revision=cp["revision"],
                    through=previous["revision"] if previous else None,
                    cases=len(alerts), mismatches=sorted(mismatches)[:25])

    def health(self):
        # A scrape must not deserialize the checkpoint, fetch policies or run the model.
        a, t = self.book.accounts, self.checkpoints
        with transaction(self.book.engine, False) as db:
            row = db.execute(select(a.c.revision, t.c.revision)
                .select_from(a.outerjoin(t, a.c.account == t.c.account))
                .where(a.c.account == self.account)).one()
        return dict(alive=self.service.listener.is_alive(), error=bool(self.service.error),
                    ready=row[1] is not None, backlog=max(0, row[0] - (row[1] or 0)))

    def report(self):
        s, t = self.service, self.checkpoints
        with transaction(self.book.engine, False) as db:
            self._consistent(db)
            head = self._revision(db)
            row = db.execute(select(t.c.revision,t.c.windows).where(s.scope(t))).first()
            recent = self.service.read(self.policies).order_by(self.policies.c.version.desc()).limit(20)
            history = [dict(r) for r in db.execute(recent).mappings()]
            policy = next((r for r in history if r["status"] == "APPROVED"), None)
            if policy is None:
                policy = self.current_policy(db) if len(history) == 20 else active([])
        profile = row.windows["profile"] if row else {}
        return dict(revision=head, through=row.revision if row else None, active=policy,
                    history=history, metrics=self.stats, error=s.error,
                    worker=s.listener.is_alive(), settings=anomaly.summary(profile, policy["config"]["cutoff"]))

    def govern(self, cmd, key, actor, *, team):
        s, t = self.service, self.policies
        note = cmd["note"].strip()
        if len(note)<5:
            raise ValueError("Record why you are making this change.")
        with transaction(self.book.engine) as db:
            row = self.book._row(db, True)
            seen = db.execute(s.read(self.intents).where(self.intents.c.intent == key)).mappings().first()
            if seen:
                if seen["command"] != cmd or seen["actor"] != actor:
                    raise Conflict("Key already used for another policy decision.")
                return dict(seen["receipt"], replayed=True)
            history = self._policies(db)
            current = active(history)
            last = history[-1] if history else current
            at = self.book.clock().isoformat()
            if cmd["op"] == "propose":
                if last["status"]=="PENDING" or current["version"]!=cmd["version"]:
                    raise Conflict("An outstanding proposal or newer policy exists.")
                if cmd["config"] == current["config"]:
                    raise ValueError("Change at least one threshold.")
                result = dict(version=last["version"]+1, status="PENDING")
                db.execute(t.insert().values(account=self.account, config=cmd["config"], maker=actor,
                                             note=note, at=at, **result))
            else:
                if last["status"]!="PENDING" or last["version"]!=cmd["version"]:
                    raise Conflict("This proposal is no longer pending.")
                if team and last["maker"]==actor:
                    raise Conflict("A different risk manager or administrator must decide this proposal.")
                approve = cmd["op"]=="approve"
                result = dict(version=last["version"], status="APPROVED" if approve else "REJECTED")
                db.execute(t.update().where(s.scope(t), t.c.version==last["version"]).values(
                    status=result["status"], checker=actor, reason=note, decision_at=at,
                    effective=row["revision"]+1 if approve else None))
            db.execute(self.intents.insert().values(account=self.account, intent=key, actor=actor,
                                                    command=cmd, receipt=result))
        self.notify()
        return dict(result, replayed=False)
