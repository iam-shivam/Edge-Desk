"""SQL-backed paper risk reports. The durable job is also the result slot.

Each saved snapshot has its own work item, so no global high-water mark can
skip unfinished work. SQLite serializes short writes with BEGIN IMMEDIATE.
PostgreSQL locks the account for saves and skips busy job rows for claims.
No database locks are held during scenario analysis.
"""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import logging
from threading import Event, Thread
import time
from uuid import uuid4

from sqlalchemy import MetaData, Table, func, select

from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.market.research import IST


log = logging.getLogger("uvicorn.error")
PENDING = ("queued", "running", "retry")


def _stamp(epoch):
    return datetime.fromtimestamp(epoch, IST).isoformat(timespec="milliseconds")


def _fingerprint(intent):
    # Idempotency uses the user request before private server-side enrichment.
    encoded = json.dumps(intent, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode("utf8")).hexdigest()


@dataclass(frozen=True)
class Claim:
    job_id: int
    token: str
    payload: dict
    attempts: int


class RiskStore:
    def __init__(self, engine, source, *, clock=time.time, lease_seconds=30,
                 max_attempts=3, retry_seconds=1):
        if lease_seconds <= 0 or not 1 <= max_attempts <= 20 or retry_seconds < 0:
            raise ValueError("Invalid risk worker timing or attempt limit.")
        self.engine, self.source, self.clock = engine, source, clock
        self.quota = None
        self.lease_seconds, self.max_attempts = lease_seconds, max_attempts
        self.retry_seconds = retry_seconds

    def start(self):
        """PaperStore.start() owns the shared Alembic migration and account."""
        meta = MetaData()
        with transaction(self.engine, False) as db:
            self.accounts = Table("edge_paper_accounts", meta, autoload_with=db)
            self.portfolios, self.versions, self.jobs = [
                Table("edge_risk_" + name, meta, autoload_with=db)
                for name in ("portfolios", "versions", "jobs")]

    def _lookup(self, db, key, fingerprint):
        v = self.versions.c
        row = db.execute(select(v.portfolio_id, v.version, v.version_id, v.fingerprint).where(
            v.account == self.source, v.request_key == key)).first()
        if not row:
            return None
        if row.fingerprint != fingerprint:
            raise Conflict("Idempotency key already used for a different risk request.")
        return dict(portfolio_id=row.portfolio_id, version=row.version, job_id=row.version_id)

    def lookup(self, key, intent):
        with transaction(self.engine, False) as db:
            return self._lookup(db, key, _fingerprint(intent))

    def save(self, key, command, intent=None):
        """Compare the expected version and atomically commit snapshot and job."""
        fingerprint = _fingerprint(command if intent is None else intent)
        p, a = self.portfolios.c, self.accounts.c
        with transaction(self.engine) as db:
            # Serialize retries even for a new portfolio where no head exists.
            revision = db.execute(select(a.revision).where(
                a.account == self.source).with_for_update()).scalar_one()
            receipt = self._lookup(db, key, fingerprint)
            if receipt:
                return receipt
            # A paper fill may arrive after the API read the positions but
            # before this transaction began. Replays use frozen inputs.
            payload = command["payload"]
            if (payload.get("origin") == "paper" and "replay_of" not in payload
                    and payload.get("paper_revision") != revision):
                raise Conflict("Paper holdings changed. Reopen the paper snapshot before saving.")
            pid, expected = command["portfolio_id"], command["expected_version"]
            version = expected + 1
            if pid is None:
                if expected != 0:
                    raise Conflict("New portfolios require expected version zero.")
                head = db.execute(self.portfolios.insert().values(
                    account=self.source, current_version=version))
                pid = head.inserted_primary_key[0]
            else:
                target = (p.account == self.source) & (p.portfolio_id == pid)
                current = db.execute(select(p.current_version).where(target)).scalar_one_or_none()
                if current is None:
                    raise ValueError("Portfolio not found.")
                if current != expected:
                    raise Conflict("Portfolio has changed. Reload its latest version.")
                db.execute(self.portfolios.update().where(target).values(current_version=version))
            now = self.clock()
            if self.quota is not None:
                self.quota.admit(db, "risk", source=self.source)
            saved = db.execute(self.versions.insert().values(
                account=self.source, portfolio_id=pid, version=version, name=command["name"],
                created_at=now, request_key=key, fingerprint=fingerprint, payload=command["payload"]))
            job_id = saved.inserted_primary_key[0]
            db.execute(self.jobs.insert().values(job_id=job_id, account=self.source,
                status="queued", due_at=now, updated_at=now))
            return dict(portfolio_id=pid, version=version, job_id=job_id)

    def _summary(self):
        v, j = self.versions.c, self.jobs.c
        return select(v.portfolio_id, v.name, v.version, v.created_at, j.job_id, j.status,
                      j.attempts, j.retries, j.recoveries, j.error, j.updated_at, j.due_at
                      ).select_from(self.versions.join(self.jobs)).where(v.account == self.source)

    @staticmethod
    def _view(row):
        result = dict(row)
        result.update(created_at=_stamp(row.created_at), updated_at=_stamp(row.updated_at),
                      due_at=_stamp(row.due_at) if row.status in PENDING else None)
        return result

    def overview(self, dead_only=False):
        p, v, j = self.portfolios.c, self.versions.c, self.jobs.c
        current = self._summary().join(self.portfolios, (p.account == v.account) &
                  (p.portfolio_id == v.portfolio_id) & (p.current_version == v.version))
        metrics = dict.fromkeys((*PENDING, "dead", "done", "retries", "recoveries"), 0)
        metrics["oldest_pending_seconds"] = 0
        grouped = select(j.status, func.count(), func.sum(j.retries), func.sum(j.recoveries),
                         func.min(v.created_at)).select_from(self.jobs.join(self.versions)).where(
                             j.account == self.source).group_by(j.status)
        with transaction(self.engine, False) as db:
            portfolios = db.execute(current.order_by(j.job_id.desc())).mappings().all()
            history = self._summary()
            if dead_only:
                history = history.where(j.status == "dead")
            jobs = db.execute(history.order_by(j.job_id.desc()).limit(50)).mappings().all()
            now = self.clock()
            for status, count, retries, recoveries, oldest in db.execute(grouped):
                metrics[status] = count
                metrics["retries"] += retries
                metrics["recoveries"] += recoveries
                if status in PENDING:
                    metrics["oldest_pending_seconds"] = max(
                        metrics["oldest_pending_seconds"], int(now - oldest))
        return dict(portfolios=[self._view(row) for row in portfolios],
                    jobs=[self._view(row) for row in jobs], metrics=metrics)

    def detail(self, portfolio_id, version=None):
        v, j = self.versions.c, self.jobs.c
        query = self._summary().add_columns(v.payload, j.report).where(v.portfolio_id == portfolio_id)
        if version is not None:
            query = query.where(v.version == version)
        with transaction(self.engine, False) as db:
            row = db.execute(query.order_by(v.version.desc()).limit(1)).mappings().first()
        if row is None:
            raise ValueError("Portfolio version not found.")
        return self._view(row)

    def _job(self, job_id):
        j = self.jobs.c
        return (j.account == self.source) & (j.job_id == job_id)

    def retry(self, job_id):
        """Requeue a dead letter, keeping its original input and job identity."""
        v, j = self.versions.c, self.jobs.c
        with transaction(self.engine) as db:
            row = db.execute(select(v.portfolio_id, v.version, j.status).select_from(
                self.jobs.join(self.versions)).where(self._job(job_id)).with_for_update()).first()
            if row is None:
                raise ValueError("Risk job not found.")
            if row.status != "dead":
                raise Conflict("Only dead jobs can be requeued.")
            if self.quota is not None:
                self.quota.admit(db, "risk", retry=True, source=self.source)
            now = self.clock()
            db.execute(self.jobs.update().where(self._job(job_id)).values(
                status="queued", attempts=0, retries=j.retries + 1, due_at=now, updated_at=now, error=None))
            return dict(portfolio_id=row.portfolio_id, version=row.version, job_id=job_id)

    def claim(self):
        """Claim one due job or reclaim an expired lease with a fresh fence."""
        j, v = self.jobs.c, self.versions.c
        with transaction(self.engine) as db:
            now = self.clock()
            due = select(j.job_id, j.attempts, j.status).where(
                j.account == self.source, j.status.in_(PENDING), j.due_at <= now
            ).order_by(j.due_at, j.job_id).limit(1).with_for_update(skip_locked=True)
            while (row := db.execute(due).first()) is not None:
                change = self.jobs.update().where(self._job(row.job_id))
                recovered = int(row.status == "running")
                if row.attempts >= self.max_attempts:
                    db.execute(change.values(status="dead", updated_at=now, token=None,
                        recoveries=j.recoveries + recovered, error="Worker attempt limit reached."))
                    continue
                token = uuid4().hex
                db.execute(change.values(status="running", attempts=row.attempts + 1, token=token,
                    updated_at=now, due_at=now + self.lease_seconds, error=None,
                    recoveries=j.recoveries + recovered))
                payload = db.execute(select(v.payload).where(
                    v.account == self.source, v.version_id == row.job_id)).scalar_one()
                return Claim(row.job_id, token, payload, row.attempts + 1)
        return None

    def _finish(self, claim, values):
        # An expired or superseded claimant can neither publish nor mark a failure.
        j = self.jobs.c
        with transaction(self.engine) as db:
            now = self.clock()
            delay = values.pop("delay", 0)
            changed = db.execute(self.jobs.update().where(
                self._job(claim.job_id), j.status == "running", j.token == claim.token, j.due_at > now
            ).values(token=None, updated_at=now, due_at=now + delay, **values))
            return changed.rowcount == 1

    def complete(self, claim, report):
        if not isinstance(report, dict):
            raise ValueError("Expected a risk report.")
        json.dumps(report, allow_nan=False)
        return self._finish(claim, dict(status="done", report=report, error=None))

    def fail(self, claim):
        if claim.attempts >= self.max_attempts:
            return self._finish(claim, dict(status="dead", error="Risk calculation failed. Retry manually."))
        return self._finish(claim, dict(status="retry", retries=self.jobs.c.retries + 1,
            delay=self.retry_seconds * 2**(claim.attempts - 1), error="Calculation failed. Retry scheduled."))


class RiskWorker:
    """One background thread per application. Only the database owns progress."""
    def __init__(self, store, calculate):
        self.store, self.calculate = store, calculate
        self.stop, self.signal = Event(), Event()
        self.thread = None

    def run_once(self):
        claim = self.store.claim()
        if claim is None:
            return False
        try:
            report = self.calculate(claim.payload)
            self.store.complete(claim, report)
        except Exception:
            # No request data, tracebacks, credentials or raw exception messages.
            # An ambiguous commit is safe: failure is conditional on the same lease.
            self.store.fail(claim)
        return True

    def _run(self):
        while not self.stop.is_set():
            self.signal.clear()
            try:
                if self.run_once():
                    continue
            except Exception:
                log.warning("Risk worker deferred a job. Retrying from persistent storage.")
            self.signal.wait(1)

    def start(self):
        if self.is_alive():
            return
        self.stop.clear()
        self.thread = Thread(target=self._run, name="edge-risk-worker", daemon=True)
        self.thread.start()

    def is_alive(self):
        return bool(self.thread and self.thread.is_alive())

    def wake(self):
        self.signal.set()

    def close(self):
        self.stop.set()
        self.wake()
        if self.thread:
            self.thread.join(timeout=4)
