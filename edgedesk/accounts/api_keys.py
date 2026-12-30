"""Short-lived, scoped read credentials for a single team database and paper source.

Only a live browser session may manage keys. Key creation and rotation return the
secret exactly once. The digest is over 256 bits of independent random material.
Identity writes and key management share the same SQL realm lock.
"""
from datetime import datetime
from hashlib import sha256
import re
import secrets

from sqlalchemy import MetaData, Table, column, func, select, table

from edgedesk.accounts.identity_store import Denied, Forbidden
from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.market.research import IST
from edgedesk.accounts import team_access

DEFAULT_DAYS = 7
MAX_DAYS = 30
MAX_KEYS = 10
TOKEN = re.compile(r"edk_[A-Za-z0-9_-]{43}")
# An explicit match is required in BOTH this read-only list and the live role
# policy. Future routes do not become accessible by inheriting a URL prefix.
SCOPES = {
    "market": ("Market data and scanner health",
               ("/api/state", "/api/health", "/api/nse")),
    "paper": ("Paper account, reconciliation, settlement and stream snapshots",
              ("/api/v1/paper", "/api/v1/paper/reconcile", "/api/v1/posttrade", "/api/v1/stream")),
    "research": ("Replay catalog, experiments and results",
                 ("/api/v1/replay", "/api/v1/experiments")),
    "risk": ("Risk portfolios and saved versions", ("/api/v1/risk",)),
    "metrics": ("Prometheus metrics only", ("/api/v1/ops/metrics",)),
    "operations": ("Operations metrics and delivery events",
                   ("/api/v1/ops/overview", "/api/v1/ops/metrics", "/api/v1/ops/events")),
}
DETAILS = {
    "research": re.compile(r"/api/v1/experiments/[0-9]+(?:/audit)?"),
    "risk": re.compile(r"/api/v1/risk/portfolios/[0-9]+"),
    "operations": re.compile(r"/api/v1/ops/events/[0-9a-f]{32}"),
}


def available(role):
    return {scope:description for scope, (description, routes) in SCOPES.items()
            if any(team_access.permitted("GET", path, role) for path in routes)}


def permitted(principal, method, path):
    if method != "GET" or not principal or not principal.get("key_id"):
        return False
    if not team_access.permitted(method, path, principal["role"]):
        return False
    for scope in principal["scopes"]:
        if scope in SCOPES and path in SCOPES[scope][1]:
            return True
        if scope in DETAILS and DETAILS[scope].fullmatch(path):
            return True
    return False


def revoke_owner(db, source, user_id, now):
    """Called within the identity transaction on a password, role or status change."""
    keys = table("edge_api_keys", *(column(k) for k in ("account","owner_id","revoked","retired")))
    k = keys.c
    changed = db.execute(keys.update().where(k.account == source, k.owner_id == user_id,
                                              k.revoked.is_(None)).values(revoked=now, retired="revoked"))
    if changed.rowcount:
        users = table("edge_identity_users", column("id"), column("username"), column("account"))
        u = users.c
        target = db.execute(select(u.username).where(u.account == source, u.id == user_id)).scalar_one()
        history = table("edge_identity_history", *(column(k) for k in
                        ("account", "at", "event", "target", "detail")))
        db.execute(history.insert().values(account=source, at=now, event="keys_revoked",
            target=target, detail="All API keys revoked after an identity change."))


def _digest(token):
    return sha256(token.encode("ascii")).hexdigest()


def _stamp(epoch):
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, IST).isoformat(timespec="seconds")


def _validate(label, scopes, days, role):
    if (not isinstance(label, str) or not 1 <= len(label) <= 60 or not label.strip()
            or not label.isprintable() or TOKEN.search(label)):
        raise ValueError("Provide a short descriptive label without credentials.")
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ValueError("Choose a lifetime of 1 to 30 days.")
    if (not isinstance(scopes, list) or not 1 <= len(scopes) <= len(SCOPES)
            or any(not isinstance(s, str) or s not in SCOPES for s in scopes)
            or len(set(scopes)) != len(scopes)):
        raise ValueError("Choose distinct read scopes.")
    if not set(scopes).issubset(available(role)):
        raise Forbidden()


class APIKeys:
    def __init__(self, engine, source, identity):
        if engine is not identity.engine or source != identity.source:
            raise ValueError("The credentials and identities must use the same database and source.")
        self.engine, self.source, self.identity = engine, source, identity
        self.clock = identity.clock

    def start(self):
        with transaction(self.engine, False) as db:
            self.keys = Table("edge_api_keys", MetaData(), autoload_with=db)

    def _session(self, db, principal):
        if not principal:
            raise Denied()
        if "key_id" in principal or not principal.get("session_id"):
            raise Forbidden()
        return self.identity._require(db, principal)

    def _active(self, now):
        k = self.keys.c
        return (k.account == self.source) & (k.revoked.is_(None)) & (k.expires > now)

    def authenticate(self, raw_token):
        """Return the current owner and scopes. Never use a key as a browser session."""
        if not isinstance(raw_token, str) or not TOKEN.fullmatch(raw_token):
            return None
        k = self.keys.c
        with transaction(self.engine, False) as db:
            row = db.execute(select(k.id, k.owner_id, k.issued_role, k.scopes).where(
                self._active(self.clock()), k.digest == _digest(raw_token))).first()
        if row is None:
            return None
        # Same user → credential lock order as identity updates. A concurrent
        # revoke between the lookup and this write invalidates the conditional update.
        with transaction(self.engine) as db:
            owner = self.identity.actor(db, row.owner_id)
            if not owner or owner["role"] != row.issued_role:
                return None
            now = self.clock()
            changed = db.execute(self.keys.update().where(self._active(now), k.id == row.id,
                k.owner_id == owner["id"]).values(last_used=now))
            if changed.rowcount != 1:
                return None
            return dict(owner, key_id=row.id, scopes=row.scopes)

    def _rows(self, viewer):
        k, u = self.keys.c, self.identity.users.c
        # The digest is never selected by public metadata queries.
        cols = [c for c in self.keys.c if c.name != "digest"]
        query = select(*cols, u.username).select_from(self.keys.join(self.identity.users,
            (k.account == u.account) & (k.owner_id == u.id))).where(k.account == self.source)
        if viewer["role"] != "admin":
            query = query.where(k.owner_id == viewer["id"])
        return query

    def _one(self, db, viewer, key_id):
        row = db.execute(self._rows(viewer).where(self.keys.c.id == key_id)).first()
        if row is None:
            raise LookupError("Key not found.")
        return row

    @staticmethod
    def _metadata(row, viewer, now):
        status = row.retired or ("expired" if row.expires <= now else "active")
        current = status == "active"
        owned = row.owner_id == viewer["id"]
        return dict(id=row.id, owner_id=row.owner_id, username=row.username, role=row.issued_role,
            label=row.label, scopes=row.scopes, hint=row.hint, status=status, expires_days=row.expires_days,
            created=_stamp(row.created), expires=_stamp(row.expires), revoked=_stamp(row.revoked),
            last_used=_stamp(row.last_used), can_rotate=owned and current,
            can_revoke=current and (owned or viewer["role"] == "admin"))

    def listing(self, principal):
        with transaction(self.engine, False) as db:
            viewer = self._session(db, principal)
            now = self.clock()
            query = self._rows(viewer)
            # Keep every active key accessible for emergency revocation even after
            # many other users have rotated their own credentials.
            k = self.keys.c
            # Use one statement so a concurrent rotation cannot show the same
            # key in both active and historical results under READ COMMITTED.
            active = self._active(now)
            past = query.with_only_columns(k.id).where(~active).order_by(k.id.desc()).limit(50)
            query = query.where(active | k.id.in_(past)).order_by(active.desc(), k.id.desc())
            keys = [self._metadata(row, viewer, now) for row in db.execute(query)]
            h = self.identity.history.c
            history = select(h.id, h.at, h.event, h.actor, h.target, h.detail).where(
                h.account == self.source, h.event.in_(("key_created","key_rotated","key_revoked","keys_revoked")))
            if viewer["role"] != "admin":
                history = history.where(h.target == viewer["username"])
            logs = [dict(row, at=_stamp(row.at))
                    for row in db.execute(history.order_by(h.id.desc()).limit(50)).mappings()]
            return dict(keys=keys, history=logs, available=available(viewer["role"]),
                        default_days=DEFAULT_DAYS, max_days=MAX_DAYS, max_keys=MAX_KEYS)

    def _issue(self, db, owner, label, scopes, days, now, previous=None):
        _validate(label, scopes, days, owner["role"])
        k = self.keys.c
        count = db.scalar(select(func.count()).select_from(self.keys).where(
            self._active(now), k.owner_id == owner["id"]))
        if count >= MAX_KEYS:
            raise Conflict("Revoke one of your active API keys before creating another.")
        token = "edk_" + secrets.token_urlsafe(32)
        saved = db.execute(self.keys.insert().values(account=self.source, owner_id=owner["id"],
            label=label.strip(), issued_role=owner["role"], scopes=sorted(scopes),
            hint="edk_…" + token[-4:], digest=_digest(token), created=now,
            expires=now + days*86400, expires_days=days))
        key_id = saved.inserted_primary_key[0]
        detail = f"Key #{key_id}, {days} days, {', '.join(sorted(scopes))}."
        if previous is not None:
            detail += f" Replaced #{previous}."
        self.identity._audit(db, "key_created" if previous is None else "key_rotated",
                             owner["username"], owner["username"], detail)
        return dict(key=self._metadata(self._one(db, owner, key_id), owner, now), token=token)

    def create(self, principal, label, scopes, expires_days=DEFAULT_DAYS):
        with self.identity._write() as db:
            owner = self._session(db, principal)
            return self._issue(db, owner, label, scopes, expires_days, self.clock())

    def _retire(self, db, key_id, now, status):
        changed = db.execute(self.keys.update().where(self._active(now), self.keys.c.id == key_id)
                             .values(revoked=now, retired=status))
        if changed.rowcount != 1:
            raise Conflict("Only an active key can be rotated or revoked.")

    def rotate(self, principal, key_id):
        with self.identity._write() as db:
            owner = self._session(db, principal)
            row = self._one(db, owner, key_id)
            if row.owner_id != owner["id"]:
                raise Forbidden()
            now = self.clock()
            self._retire(db, key_id, now, "rotated")
            # Any insert or audit failure also rolls back the retirement.
            return self._issue(db, owner, row.label, row.scopes, row.expires_days, now, previous=key_id)

    def revoke(self, principal, key_id):
        with self.identity._write() as db:
            viewer = self._session(db, principal)
            row = self._one(db, viewer, key_id)
            now = self.clock()
            if row.retired != "revoked":
                self._retire(db, key_id, now, "revoked")
                self.identity._audit(db, "key_revoked", viewer["username"], row.username, f"Key #{key_id}.")
            return dict(key=self._metadata(self._one(db, viewer, key_id), viewer, now))
