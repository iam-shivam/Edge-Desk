"""Team request windows and atomic admission for expensive paper-workspace jobs.

A policy row serializes updates per source. PostgreSQL uses READ COMMITTED for
writes and SQLite obtains its write lock before any reads. Domain writers call
admit() *after* their receipt lookup, under their existing transaction. Never
lock a job from this module: an operator can retry a failed job while another
writer already holds the paper-account lock.
"""
from datetime import datetime, timedelta
from math import ceil
import re
import time

from sqlalchemy import MetaData, Table, func, select

from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.market.research import IST


DEFAULTS = dict(credential_rpm=600, account_rpm=3000, daily_jobs=100, active_jobs=8)
MAXIMUM = dict(credential_rpm=60_000, account_rpm=600_000, daily_jobs=100_000, active_jobs=1000)
CATEGORIES = ("risk", "experiment", "replay")
ACTIVE = ("queued","running","retry")


class QuotaExceeded(RuntimeError):
    def __init__(self, scope, message, retry_after):
        self.scope = scope
        self.retry_after = max(1, ceil(retry_after))
        super().__init__(message)


def _subject(user_id, key_id):
    for value in (user_id,) if key_id is None else (user_id,key_id):
        if type(value) is not int or not 0 < value < 2**63:
            raise ValueError("Use the authenticated user or key ID.")
    return f"user:{user_id}" if key_id is None else f"key:{key_id}"


def _limits(row):
    return {name:row[name] for name in DEFAULTS}


def _daily(row, now):
    day = datetime.fromtimestamp(now, IST).date()
    stamp = day.isoformat()
    counts = {k:row[k] if row["day"] == stamp else 0 for k in CATEGORIES}
    reset = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=IST)
    return dict(counts, day=stamp, used=sum(counts.values()), reset=int(reset.timestamp()))


class QuotaStore:
    def __init__(self, engine, source, clock=time.time):
        self.engine, self.source, self.clock = engine, source, clock

    def start(self):
        """Called after account provisioning and migrations. No startup reset."""
        meta = MetaData()
        with transaction(self.engine) as db:
            self.policy, self.buckets, self.history = [
                Table("edge_quota_" + name, meta, autoload_with=db)
                for name in ("policies","buckets","history")]
            self.users = meta.tables["edge_identity_users"]
            self.jobs = dict(risk=Table("edge_risk_jobs", meta, autoload_with=db),
                             experiment=Table("edge_experiment_runs", meta, autoload_with=db))
            account = meta.tables["edge_paper_accounts"].c.account
            db.execute(select(account).where(account == self.source).with_for_update()).one()
            p = self.policy.c
            if db.scalar(select(p.account).where(p.account == self.source)) is None:
                now = self.clock()
                db.execute(self.policy.insert().values(account=self.source, version=0, **DEFAULTS,
                    minute=int(now//60), requests=0, day=datetime.fromtimestamp(now,IST).date().isoformat(),
                    risk=0, experiment=0, replay=0))

    def _policy(self, db, *, lock=True):
        query = select(self.policy).where(self.policy.c.account == self.source)
        if lock:
            query = query.with_for_update()
        return db.execute(query).mappings().one()

    def _usage(self, db, row, subject, minute):
        if row["minute"] != minute:
            return 0, 0
        b = self.buckets.c
        count = db.scalar(select(b.requests).where(b.account == self.source, b.subject == subject))
        return count or 0, row["requests"]

    def consume(self, user_id, key_id=None):
        """Charge an authenticated call to both counters or neither.

        Keys and browser users have separate buckets. Sessions for the same
        browser user share one bucket. Only trusted numeric identifiers enter
        the table. A rejected subject cannot allocate a new row.
        """
        subject = _subject(user_id, key_id)
        with transaction(self.engine) as db:
            row = self._policy(db)
            now = self.clock()
            minute = int(now//60)
            reset = (minute+1)*60
            used, total = self._usage(db,row,subject,minute)
            if total >= row["account_rpm"]:
                raise QuotaExceeded("account","Workspace request limit reached.",reset-now)
            if used >= row["credential_rpm"]:
                raise QuotaExceeded("credential","Credential request limit reached.",reset-now)
            b = self.buckets.c
            if row["minute"] != minute:
                db.execute(self.buckets.delete().where(b.account == self.source))
            if used:
                db.execute(self.buckets.update().where(b.account == self.source,
                           b.subject == subject).values(requests=used+1))
            else:
                db.execute(self.buckets.insert().values(account=self.source, subject=subject, requests=1))
            db.execute(self.policy.update().where(self.policy.c.account == self.source)
                       .values(minute=minute, requests=total+1))
            return dict(limit=min(row["credential_rpm"],row["account_rpm"]),
                        remaining=min(row["credential_rpm"]-used,row["account_rpm"]-total)-1,
                        reset=reset, credential=used+1, account=total+1)

    def _active(self, db):
        # One snapshot of both queues. Consumers can reduce occupancy while
        # this query runs. Only a writer holding our policy lock can increase it.
        counts = [select(func.count()).select_from(table).where(
                  table.c.account == self.source, table.c.status.in_(ACTIVE)).scalar_subquery().label(name)
                  for name, table in self.jobs.items()]
        values = db.execute(select(*counts)).mappings().one()
        return dict(values, used=sum(values.values()))

    def admit(self, db, category, *, retry=False, source=None):
        """Reserve capacity before inserting a job or changing its terminal state.

        The caller commits the reservation along with the job and its receipt.
        A failed or cancelled accepted job still consumed the daily budget.
        Requeueing that same job checks capacity without a second daily debit.
        """
        if db.engine is not self.engine or not db.in_transaction():
            raise RuntimeError("Job admission needs the caller's open transaction.")
        if source is not None and source != self.source:
            raise RuntimeError("Job admission must use the current account's policy.")
        if category not in CATEGORIES or (retry and category == "replay"):
            raise ValueError("Unknown job quota.")
        row = self._policy(db)
        now = self.clock()
        daily = _daily(row,now)
        if not retry and daily["used"] >= row["daily_jobs"]:
            raise QuotaExceeded("daily","Daily job budget exhausted. Resets at midnight IST.",
                                daily["reset"]-now)
        if category != "replay" and self._active(db)["used"] >= row["active_jobs"]:
            raise QuotaExceeded("active","All risk and experiment slots are occupied. Retry shortly.", 2)
        if not retry:
            daily[category] += 1
        # Even a requeue updates this row. Concurrent PostgreSQL transactions
        # using stronger isolation must restart instead of using stale occupancy.
        db.execute(self.policy.update().where(self.policy.c.account == self.source).values(
            day=daily["day"], **{k:daily[k] for k in CATEGORIES}))

    def _user(self, db, user, lock=False):
        u = self.users.c
        query = select(u.id,u.role,u.username).where(
            u.account == self.source, u.id == user["id"], u.enabled.is_(True))
        if lock:
            query = query.with_for_update()
        principal = db.execute(query).first()
        if principal is None:
            raise PermissionError("Active team membership required.")
        return principal

    def _overview(self, db, user, principal):
        row = self._policy(db, lock=False)
        now = self.clock()
        minute = int(now//60)
        subject = _subject(principal.id,user.get("key_id"))
        used, total = self._usage(db,row,subject,minute)
        history = []
        browser = user.get("key_id") is None
        if browser and principal.role in ("admin","auditor"):
            h = self.history.c
            changes = select(h.version,h.actor,h.at,h.reason,h.previous_limits,h.new_limits).where(
                h.account == self.source).order_by(h.version.desc()).limit(25)
            history = [dict(version=r.version, actor=r.actor, at=r.at, reason=r.reason,
                       before=r.previous_limits, after=r.new_limits) for r in db.execute(changes)]
        return dict(version=row["version"], limits=_limits(row), history=history,
                    requests=dict(credential=used,account=total,reset=(minute+1)*60),
                    daily=_daily(row,now), active=self._active(db), can_edit=browser and principal.role=="admin")

    def overview(self, user):
        with transaction(self.engine, False) as db:
            if db.dialect.name == "postgresql":
                db.execution_options(isolation_level="REPEATABLE READ")
            return self._overview(db,user,self._user(db,user))

    def update(self, user, key, version, limits, reason):
        """Append the actor and reviewed changes without clearing spent budgets."""
        if user.get("key_id") is not None:
            raise PermissionError("Use an administrator's browser session to change limits.")
        if type(version) is not int or not 0 <= version < 2**63:
            raise ValueError("Use a valid configuration version.")
        if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise ValueError("Use a simple idempotency key up to 96 characters.")
        if set(limits) != set(MAXIMUM) or any(type(v) is not int or not 1<=v<=MAXIMUM[k]
                                             for k,v in limits.items()):
            raise ValueError("Choose a positive limit within each supported range.")
        reason = reason.strip()
        if not reason.isprintable() or not 5 <= len(reason) <= 200:
            raise ValueError("Use a printable reason with 5 to 200 characters.")
        with transaction(self.engine) as db:
            actor = self._user(db,user,lock=True)
            if actor.role != "admin":
                raise PermissionError("Administrator access required.")
            row = self._policy(db)
            h = self.history.c
            prior = db.execute(select(h.version,h.new_limits,h.reason).where(
                h.account == self.source, h.actor_id == actor.id, h.request_key == key)).first()
            if prior:
                if prior.version != version+1 or prior.new_limits != limits or prior.reason != reason:
                    raise Conflict("This request key already identifies a different change.")
            else:
                if row["version"] != version:
                    raise Conflict("Limits changed. Refresh before applying your changes.")
                db.execute(self.policy.update().where(self.policy.c.account == self.source)
                           .values(version=version+1, **limits))
                db.execute(self.history.insert().values(account=self.source, version=version+1,
                           actor_id=actor.id, actor=actor.username, at=self.clock(), reason=reason,
                           request_key=key, previous_limits=_limits(row), new_limits=limits))
            return dict(self._overview(db,user,actor), replayed=bool(prior), applied_version=version+1)
