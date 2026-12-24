"""Leased, opt-in end-of-day audit. Jobs never settle, adjust or place orders."""
from datetime import date, datetime, timedelta
import os
import re
import secrets

from sqlalchemy import MetaData, Table, select

from edgedesk.settlement import posttrade
from edgedesk.accounts.identity_store import Denied, Forbidden
from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.market.research import IST


def _stamp(value):
    return datetime.fromtimestamp(value, IST).isoformat(timespec="seconds") if value is not None else None


def _enabled(policy):
    return os.getenv("EDGE_EOD_AUDIT") == "1" if policy.enabled is None else policy.enabled


def _cutoff(now):
    return now.replace(hour=16, minute=0, second=0, microsecond=0)


class LostLease(Exception):
    """The caller must abandon its transaction before returning to the supervisor."""


class DailyClose:
    """One account, one source, one scheduled audit receipt per IST business date.

    The policy row serializes claims, operator commands and posting. The paper
    lock is acquired second for the actual audit transaction. Acknowledgement
    is separate so an interrupted worker can recover from the existing receipt.
    """
    def __init__(self, book, settlement, identity=None, *, lease_seconds=60, max_attempts=3, retry_seconds=30):
        self.engine, self.source = book.engine, book.source
        for component in (settlement, identity):
            if component is not None and (component.engine is not self.engine or component.source != self.source):
                raise ValueError("Daily close components must belong to the same book.")
        if lease_seconds <= 0 or not 1 <= max_attempts <= 20 or retry_seconds < 0:
            raise ValueError("Invalid daily close retry policy.")
        self.book, self.settlement, self.identity = book, settlement, identity
        self.lease, self.max_attempts, self.retry_seconds = lease_seconds, max_attempts, retry_seconds

    def _now(self):
        return self.book.clock().astimezone(IST)

    def start(self):
        meta = MetaData()
        with transaction(self.engine) as db:
            self.policy, self.jobs, self.history = [
                Table("edge_close_" + name, meta, autoload_with=db, resolve_fks=False)
                for name in ("policy", "jobs", "history")]
            existing = select(self.policy.c.account).where(self.policy.c.account == self.source)
            if db.execute(existing).first() is None:
                account = self.book.accounts.c.account
                db.execute(select(account).where(account == self.source).with_for_update()).one()
                if db.execute(existing).first() is None:
                    db.execute(self.policy.insert().values(account=self.source, version=0))
            policy = self._lock(db)
            # The process default can change between launches. A book that
            # explicitly opted in or out always keeps its own decision.
            if policy.enabled is None and _enabled(policy) != bool(policy.observed):
                now = self._now()
                if policy.observed:
                    self._pause(db, policy.observed, now)
                observed = now.date().isoformat() if _enabled(policy) else None
                db.execute(self.policy.update().where(self.policy.c.account == self.source)
                           .values(observed=observed))
        self.settlement._close_policy = self.policy

    def _lock(self, db):
        return db.execute(select(self.policy).where(
            self.policy.c.account == self.source).with_for_update()).one()

    def _where(self, day):
        j = self.jobs.c
        return (j.account == self.source) & (j.business_date == day)

    def _job(self, db, day):
        return db.execute(select(self.jobs).where(self._where(day))).first()

    def _holidays(self, db):
        t = self.settlement.log.c
        calendar = db.scalar(select(t.event).where(t.account == self.source,
            t.event["kind"].as_string() == "CALENDAR").order_by(t.version.desc()).limit(1))
        return set(calendar["holidays"]) if calendar else set()

    def _new(self, db, day, now, status, message, due=None):
        db.execute(self.jobs.insert().values(account=self.source, business_date=day, status=status,
                   attempts=0, streak=0, version=1, due=due, updated=now.timestamp(), message=message))

    def _change(self, db, day, now, status, message, *, token=None, due=None, **values):
        db.execute(self.jobs.update().where(self._where(day)).values(
            version=self.jobs.c.version + 1, status=status, updated=now.timestamp(),
            token=token, due=due, message=message, **values))

    def _recover(self, db, day, now):
        """A committed audit and outbox event are authoritative even after a worker crash."""
        t = self.settlement.log.c
        event = db.scalar(select(t.event).where(t.account == self.source, t.request_key == "eod:" + day))
        if event is None:
            return False
        if not event.get("scheduled") or event["as_of"] != day or event["kind"] != "AUDIT":
            raise Conflict("Invalid scheduled audit receipt. Review the settlement book.")
        ok = event["audit"]["ok"]
        message = "Audit recorded." if ok else "Audit recorded with differences. Review settlement."
        self._change(db, day, now, "completed", message, audit_ok=ok, audit_version=event["version"])
        return True

    def _pause(self, db, day, now):
        job = self._job(db, day)
        if job and job.status in ("running", "pending", "retry", "skipped"):
            if not self._recover(db, day, now):
                self._change(db, day, now, "skipped", "Daily close disabled.", streak=0)

    def _roll(self, db, observed, now, holidays):
        """Mark unobserved business days without fabricating historical balances."""
        today = now.date()
        if observed == today.isoformat():
            return
        if observed and observed > today.isoformat():
            raise Conflict("Daily close clock moved backwards.")
        cursor = date.fromisoformat(observed) if observed else today
        while cursor < today:
            day = cursor.isoformat()
            job = self._job(db, day)
            if job is None and posttrade.business(day, holidays):
                self._new(db, day, now, "missed", "No closing check observed. No historical snapshot created.")
            elif job and job.status in ("pending", "retry", "running") and not self._recover(db, day, now):
                if posttrade.business(day, holidays):
                    self._change(db, day, now, "missed", "Cutoff passed without a completed audit. Review manually.")
                else:
                    self._change(db, day, now, "skipped", "Weekend or configured holiday.")
            cursor += timedelta(days=1)
        db.execute(self.policy.update().where(self.policy.c.account == self.source)
                   .values(observed=today.isoformat()))

    def _prepare(self, db, policy, now):
        today = now.date().isoformat()
        holidays = self._holidays(db)
        self._roll(db, policy.observed, now, holidays)
        job = self._job(db, today)
        if job is None:
            message = "Waiting for 16:00 IST." if now.hour < 16 else "Waiting for the next worker poll."
            self._new(db, today, now, "pending", message, _cutoff(now).timestamp())
            job = self._job(db, today)
        if job.status in ("completed", "failed", "missed"):
            return None
        if job.status == "running" and job.due > now.timestamp():
            return None
        if self._recover(db, today, now):
            return None
        if not posttrade.business(today, holidays):
            if job.status != "skipped" or job.due is not None:
                self._change(db, today, now, "skipped", "Weekend or configured holiday.")
            return None
        if now.hour < 16:
            if job.status == "skipped":
                self._change(db, today, now, "pending", "Waiting for 16:00 IST.", due=_cutoff(now).timestamp())
            return None
        if job.due is not None and job.due > now.timestamp():
            return None
        return job

    def claim(self):
        with transaction(self.engine) as db:
            policy = self._lock(db)
            if not _enabled(policy):
                return None
            now = self._now()
            job = self._prepare(db, policy, now)
            if not job:
                return None
            if job.streak >= self.max_attempts:
                self._change(db, job.business_date, now, "failed", "Lease expired. Review before retrying.")
                return None
            token = secrets.token_hex(16)
            self._change(db, job.business_date, now, "running", "Checking the settlement book.",
                         token=token, due=now.timestamp()+self.lease, attempts=job.attempts+1,
                         streak=job.streak+1)
            return dict(date=job.business_date, token=token, version=job.version+1)

    def _owned(self, db, claim):
        policy = self._lock(db)
        now = self._now()
        if not _enabled(policy) or now.date().isoformat() != claim["date"]:
            return None
        job = self._job(db, claim["date"])
        if (job and job.status == "running" and job.token == claim["token"]
                and job.version == claim["version"] and job.due > now.timestamp()):
            return job
        return None

    def execute(self, claim):
        """Post the existing audit and its transactional outbox record, then release SQL."""
        try:
            with transaction(self.engine) as db:
                job = self._owned(db, claim)
                if not job:
                    return False
                day = job.business_date
                result = self.settlement.submit_in(db, self.book, "eod:" + day, "eod", {})
                now = self._now()
                if job.due <= now.timestamp() or day != now.date().isoformat():
                    raise LostLease()
                if not result:
                    # A late fill can make the same book eligible on a later poll.
                    self._change(db, day, now, "skipped", "No eligible activity or ledger date is projected.",
                                 due=now.timestamp()+60, streak=0, attempts=job.attempts-1)
                return result
        except LostLease:
            return False

    def complete(self, claim):
        with transaction(self.engine) as db:
            if not self._owned(db, claim):
                return False
            return self._recover(db, claim["date"], self._now())

    def _failed(self, claim):
        with transaction(self.engine) as db:
            job = self._owned(db, claim)
            now = self._now()
            if not job or self._recover(db, job.business_date, now):
                return
            if job.streak >= self.max_attempts:
                self._change(db, job.business_date, now, "failed", "Audit failed. Check storage and book integrity.")
            else:
                wait = min(3600, self.retry_seconds * 2**(job.streak-1))
                self._change(db, job.business_date, now, "retry", "Audit interrupted. Automatic retry scheduled.",
                             due=now.timestamp()+wait)

    def run_once(self):
        claim = self.claim()
        if not claim:
            return False
        try:
            return self.execute(claim) and self.complete(claim)
        except Exception:
            # Never persist a driver message or personal book data. A total
            # storage outage leaves a recoverable lease for the next poll.
            self._failed(claim)
            return False

    def _actor(self, db, principal):
        if self.identity is None and principal is None:
            return "personal"
        if self.identity and principal and not principal.get("key_id"):
            try:
                return self.identity._require(db, principal, ("admin", "risk"))["username"]
            except (Denied, Forbidden, KeyError):
                pass
        raise PermissionError("Use an active administrator or risk manager session.")

    def configure(self, principal, key, version, enabled, reason):
        if type(enabled) is not bool:
            raise ValueError("Choose whether daily close is enabled.")
        return self._command(principal, key, version, reason, "enabled" if enabled else "disabled", None)

    def retry(self, principal, key, date, version, reason):
        return self._command(principal, key, version, reason, "retry", posttrade.iso(date))

    def _command(self, principal, key, version, reason, action, day):
        if type(version) is not int or not 0 <= version < 2**63-1:
            raise ValueError("Use the displayed version.")
        if not isinstance(key, str) or not re.fullmatch("[A-Za-z0-9_-]{1,96}", key):
            raise ValueError("Invalid request key.")
        if not isinstance(reason, str) or not reason.strip().isprintable() or not 5 <= len(reason.strip()) <= 200:
            raise ValueError("Use a printable reason of 5 to 200 characters.")
        reason = reason.strip()
        with (self.identity._write() if self.identity else transaction(self.engine)) as db:
            actor = self._actor(db, principal)
            policy = self._lock(db)
            now = self._now()
            today = now.date().isoformat()
            h = self.history.c
            saved = db.execute(select(self.history).where(h.account == self.source, h.actor == actor,
                                                          h.request_key == key)).first()
            if saved:
                if (saved.action, saved.business_date, saved.version, saved.reason) != (action, day, version, reason):
                    raise Conflict("This request key was already used for another decision.")
            else:
                if action == "retry":
                    job = self._job(db, day)
                    if not job:
                        raise LookupError("Daily close job unavailable.")
                    if not (_enabled(policy) and day == today and job.status == "failed" and job.version == version):
                        raise Conflict("Refresh the job. Retry is available only for today's failed audit.")
                    self._change(db, day, now, "retry", "Manual retry requested.", due=now.timestamp(), streak=0)
                else:
                    if policy.version != version:
                        raise Conflict("Daily close policy changed. Refresh and review.")
                    enabled = action == "enabled"
                    if _enabled(policy):
                        self._roll(db, policy.observed, now, self._holidays(db))
                    db.execute(self.policy.update().where(self.policy.c.account == self.source).values(
                        version=version+1, enabled=enabled, observed=today if enabled else None))
                    if enabled:
                        self._prepare(db, self._lock(db), now)
                    else:
                        self._pause(db, today, now)
                db.execute(self.history.insert().values(account=self.source, actor=actor, request_key=key,
                           reason=reason, version=version, business_date=day, action=action, at=now.timestamp()))
            return self._overview(db, now)

    def _overview(self, db, now):
        policy = db.execute(select(self.policy).where(self.policy.c.account == self.source)).one()
        enabled = _enabled(policy)
        today = now.date().isoformat()
        deadline = _cutoff(now)
        if enabled:
            holidays = self._holidays(db)
            while deadline <= now or not posttrade.business(deadline.date().isoformat(), holidays):
                deadline += timedelta(days=1)
        j, h = self.jobs.c, self.history.c
        jobs = db.execute(select(self.jobs).where(j.account == self.source).order_by(j.business_date.desc()).limit(90))
        items = [dict(date=r.business_date, status=r.status, version=r.version, attempts=r.attempts,
                      updated=_stamp(r.updated), next_attempt=_stamp(r.due), audit_version=r.audit_version,
                      audit_ok=r.audit_ok, message=r.message,
                      can_retry=enabled and r.status == "failed" and r.business_date == today) for r in jobs]
        actions = db.execute(select(self.history).where(h.account == self.source).order_by(h.id.desc()).limit(50))
        return dict(enabled=enabled, mode="environment" if policy.enabled is None else "override",
                    version=policy.version, today=today, max_attempts=self.max_attempts, jobs=items,
                    next_due=deadline.isoformat() if enabled else None,
                    history=[dict(actor=r.actor, at=_stamp(r.at), action=r.action, date=r.business_date,
                                  reason=r.reason) for r in actions])

    def overview(self):
        with transaction(self.engine, False) as db:
            if db.dialect.name == "postgresql":
                db.execution_options(isolation_level="REPEATABLE READ")
            return self._overview(db, self._now())
