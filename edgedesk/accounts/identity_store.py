"""Local team identity. SQL owns roles, session rotation, revocations and lockouts."""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import hmac
import math
import re
import secrets
from threading import BoundedSemaphore
import time

from sqlalchemy import MetaData, Table, select, text

from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.market.research import IST

ACCESS_SECONDS = 600
SESSION_SECONDS = 8 * 3600
FAILURES = 5
COOLDOWN = 60
ROLES = ("admin", "risk", "trader", "analyst", "auditor")
USERNAME = r"[a-z][a-z0-9_.-]{2,39}"
REFRESH_FORMAT = re.compile(r"([0-9a-f]{32})\.[A-Za-z0-9_-]{43}")
ISSUER, AUDIENCE = "edge-desk", "edge-team"
# Bound concurrent Argon2 memory use without holding a SQL transaction.
_HASH_LIMIT = BoundedSemaphore(2)


class Denied(Exception):
    """The caller lacks a current team session."""


class Forbidden(Exception):
    """The caller has a session but lacks this permission."""


class Cooldown(Exception):
    def __init__(self, seconds):
        self.seconds = max(1, math.ceil(seconds))


def provisioned(engine, source=None):
    """Called after PaperStore.start() to guard the unauthenticated personal mode."""
    query = "SELECT 1 FROM edge_identity_users"
    if source is not None:
        query += " WHERE account=:source"
    with transaction(engine, False) as db:
        return db.execute(text(query + " LIMIT 1"), {"source": source}).first() is not None


def _stamp(value):
    return datetime.fromtimestamp(value, IST).isoformat(timespec="seconds")


def _actor(row):
    return dict(id=row.id, username=row.username, role=row.role)


def _public(row):
    return dict(_actor(row), enabled=row.enabled, created=_stamp(row.created))


def _subject(username):
    # Do not persist arbitrary login form text (including accidental passwords).
    return hashlib.sha256(username.encode("utf8")).hexdigest()


class IdentityStore:
    def __init__(self, engine, source, secret, *, clock=time.time):
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("Use at least 32 random bytes for the team signing secret.")
        # The personal simulator and offline previews never import auth dependencies.
        import jwt
        from argon2 import PasswordHasher, Type
        from argon2.exceptions import VerificationError, InvalidHashError
        self.engine, self.source, self.secret, self.clock = engine, source, secret, clock
        self.jwt = jwt
        self.hasher = PasswordHasher(type=Type.ID)
        self.hash_errors = (VerificationError, InvalidHashError)
        self.epoch = hmac.digest(secret, b"edge-session-epoch", "sha256").hex()
        self._dummy = self._hash(secrets.token_hex(32))

    def start(self):
        meta = MetaData()
        with transaction(self.engine) as db:
            self.realms, self.users, self.sessions, self.throttles, self.history = [
                Table("edge_identity_" + name, meta, autoload_with=db)
                for name in ("realms", "users", "sessions", "throttles", "history")]
            accounts = meta.tables["edge_paper_accounts"].c
            db.execute(select(accounts.account).where(accounts.account == self.source).with_for_update()).one()
            r = self.realms.c
            if not db.execute(select(r.account).where(r.account == self.source)).first():
                db.execute(self.realms.insert().values(account=self.source))

    @contextmanager
    def _write(self):
        # Named source lock orders bootstrap, role changes and token rotation.
        with transaction(self.engine) as db:
            r = self.realms.c
            db.execute(select(r.account).where(r.account == self.source).with_for_update()).one()
            yield db

    def _audit(self, db, event, actor=None, target=None, detail=""):
        db.execute(self.history.insert().values(account=self.source, at=self.clock(), event=event,
                                                actor=actor, target=target, detail=detail))

    def _hash(self, password):
        if not isinstance(password, str) or not 12 <= len(password) <= 128 or not password.strip():
            raise ValueError("Choose a password of 12 to 128 characters.")
        with _HASH_LIMIT:
            return self.hasher.hash(password)

    def _verify(self, encoded, password):
        with _HASH_LIMIT:
            try:
                return self.hasher.verify(encoded, password)
            except self.hash_errors:
                return False

    def _user(self, db, uid):
        u = self.users.c
        return db.execute(select(self.users).where(u.account == self.source, u.id == uid)).first()

    def actor(self, db, user_id):
        """Approval checks lock a current, enabled user in the caller's transaction."""
        u = self.users.c
        row = db.execute(select(u.id, u.username, u.role).where(
            u.account == self.source, u.id == user_id, u.enabled.is_(True)).with_for_update()).first()
        return _actor(row) if row else None

    def bootstrap(self, username, password):
        return self._create(None, username, password, "admin")

    def create(self, principal, username, password, role):
        if not principal or principal["role"] != "admin":
            raise Forbidden()
        return self._create(principal, username, password, role)

    def _create(self, principal, username, password, role):
        if not isinstance(username, str) or not re.fullmatch(USERNAME, username) or role not in ROLES:
            raise ValueError("Choose a valid role and lowercase username of 3 to 40 characters.")
        encoded = self._hash(password)
        with self._write() as db:
            u = self.users.c
            existing = select(u.id).where(u.account == self.source)
            if principal is None:
                if db.execute(existing).first():
                    raise Conflict("This source already has team users.")
                admin = None
            else:
                admin = self._require(db, principal, ("admin",))["username"]
                if db.execute(existing.where(u.username == username)).first():
                    raise Conflict("Username already registered.")
            row = db.execute(self.users.insert().values(account=self.source, username=username,
                role=role, password_hash=encoded, created=self.clock(), enabled=True))
            self._audit(db, "bootstrap" if admin is None else "user_created", admin, username, role)
            return _public(self._user(db, row.inserted_primary_key[0]))

    def _live(self):
        s = self.sessions.c
        return ((s.account == self.source) & (s.epoch == self.epoch) & (s.revoked.is_(None)) &
                (s.expires > self.clock()))

    def _principal(self, db, uid, sid, jti=None):
        u, s = self.users.c, self.sessions.c
        query = select(u.id, u.username, u.role).select_from(self.users.join(self.sessions)).where(
            self._live(), s.id == sid, u.id == uid, u.enabled.is_(True))
        if jti is not None:
            query = query.where(s.jti == jti)
        row = db.execute(query).first()
        return dict(_actor(row), session_id=sid) if row else None

    def _require(self, db, principal, roles=ROLES):
        if not principal:
            raise Denied()
        current = self._principal(db, principal["id"], principal["session_id"])
        if not current:
            raise Denied()
        if current["role"] not in roles:
            raise Forbidden()
        return current

    def authenticate(self, access_token):
        if not isinstance(access_token, str) or len(access_token) > 2048 or not access_token.isascii():
            return None
        try:
            claims = self.jwt.decode(access_token, self.secret, algorithms=["HS256"],
                issuer=ISSUER, audience=AUDIENCE, options={
                    "require": ["iss", "aud", "sub", "sid", "jti", "iat", "exp", "account"],
                    # Verify these below against the same clock as SQL lease expiry.
                    "verify_exp": False, "verify_iat": False})
            issued, expires = claims["iat"], claims["exp"]
            if (claims["account"] != self.source or type(issued) is not int or type(expires) is not int
                    or not issued <= self.clock() < expires or expires - issued > ACCESS_SECONDS
                    or not re.fullmatch(r"[1-9][0-9]{0,9}", claims["sub"])
                    or not all(re.fullmatch(r"[a-f0-9]{32}", claims[k]) for k in ("jti", "sid"))):
                return None
        except (self.jwt.InvalidTokenError, ValueError, TypeError):
            return None
        with transaction(self.engine, False) as db:
            return self._principal(db, int(claims["sub"]), claims["sid"], claims["jti"])

    def _refresh_digest(self, value):
        return hmac.digest(self.secret, b"edge-refresh\0" + value.encode("ascii"), "sha256").hex()

    def _issue(self, db, user, previous=None):
        now = int(self.clock())
        sid = previous.id if previous else secrets.token_hex(16)
        expires = int(previous.expires) if previous else now + SESSION_SECONDS
        if expires <= now:
            raise Denied()
        jti = secrets.token_hex(16)
        refresh = sid + "." + secrets.token_urlsafe(32)
        values = dict(jti=jti, refresh_hash=self._refresh_digest(refresh))
        if previous:
            s = self.sessions.c
            db.execute(self.sessions.update().where(self._live(), s.id == sid).values(**values))
        else:
            db.execute(self.sessions.insert().values(id=sid, account=self.source, user_id=user.id,
                created=now, expires=expires, epoch=self.epoch, **values))
        until = min(expires, now + ACCESS_SECONDS)
        claims = dict(iss=ISSUER, aud=AUDIENCE, sub=str(user.id), account=self.source, sid=sid,
                      jti=jti, iat=now, exp=until)
        access = self.jwt.encode(claims, self.secret, algorithm="HS256")
        return dict(user=dict(_actor(user), session_id=sid), access=access, refresh=refresh,
                    access_age=until-now, refresh_age=expires-now)

    def _check_cooldown(self, db, subject):
        t = self.throttles.c
        row = db.execute(select(t.failed, t.until).where(
            t.account == self.source, t.subject == subject, t.until > self.clock())).first()
        if row and row.failed >= FAILURES:
            raise Cooldown(row.until - self.clock())
        return row.failed if row else 0

    def _attempt(self, db, username, known, valid):
        subject = _subject(username)
        failed = self._check_cooldown(db, subject)
        t = self.throttles.c
        now = self.clock()
        db.execute(self.throttles.delete().where(t.account == self.source,
            (t.subject == subject) | (t.until <= now)))
        if valid:
            return None
        failed += 1
        locked = failed >= FAILURES
        db.execute(self.throttles.insert().values(account=self.source, subject=subject, failed=failed,
            until=now + (COOLDOWN if locked else 600)))
        self._audit(db, "cooldown" if locked else "login_failed", target=username if known else None)
        return Cooldown(COOLDOWN) if locked else Denied()

    def login(self, username, password):
        u = self.users.c
        if (not isinstance(username, str) or not re.fullmatch(USERNAME, username) or
                not isinstance(password, str) or not 1 <= len(password) <= 128):
            raise Denied()
        query = select(self.users).where(u.account == self.source, u.username == username)
        with transaction(self.engine, False) as db:
            self._check_cooldown(db, _subject(username))
            first = db.execute(query).first()
        verified = self._verify(first.password_hash if first else self._dummy, password)
        with self._write() as db:
            row = db.execute(query).first()
            valid = verified and first and row and row.enabled and row.password_hash == first.password_hash
            error = self._attempt(db, username, bool(row), valid)
            if not error:
                self._audit(db, "login", username)
                return self._issue(db, row)
        # Commit the failure count before returning an error.
        raise error

    def _refresh_row(self, db, value):
        match = REFRESH_FORMAT.fullmatch(value) if isinstance(value, str) else None
        if not match:
            return None
        s = self.sessions.c
        row = db.execute(select(self.sessions).where(self._live(), s.id == match[1])).first()
        if row and hmac.compare_digest(row.refresh_hash, self._refresh_digest(value)):
            return row
        return None

    def refresh(self, token):
        with self._write() as db:
            row = self._refresh_row(db, token)
            if not row:
                raise Denied()
            user = self._user(db, row.user_id)
            if not user or not user.enabled:
                raise Denied()
            self._audit(db, "refresh", user.username)
            return self._issue(db, user, row)

    def _revoke(self, db, user_id, sid=None):
        if sid is None:
            from edgedesk.accounts.api_keys import revoke_owner
            revoke_owner(db, self.source, user_id, self.clock())
        s = self.sessions.c
        change = self.sessions.update().where(s.account == self.source, s.user_id == user_id,
                                              s.revoked.is_(None))
        if sid:
            change = change.where(s.id == sid)
        db.execute(change.values(revoked=self.clock()))

    def logout(self, principal, refresh):
        with self._write() as db:
            if not principal:
                row = self._refresh_row(db, refresh)
                if not row:
                    return
                principal = self._principal(db, row.user_id, row.id)
            if principal:
                self._revoke(db, principal["id"], principal["session_id"])
                self._audit(db, "logout", principal["username"])

    def password(self, principal, current_password, new_password):
        with transaction(self.engine, False) as db:
            user = self._require(db, principal)
            self._check_cooldown(db, _subject(user["username"]))
            old = self._user(db, user["id"]).password_hash
        verified = self._verify(old, current_password)
        if verified and current_password == new_password:
            raise ValueError("Use a different password.")
        replacement = self._hash(new_password) if verified else None
        with self._write() as db:
            user = self._require(db, principal)
            uid = user["id"]
            row = self._user(db, uid)
            error = self._attempt(db, row.username, True, verified and row.password_hash == old)
            if not error:
                u = self.users.c
                db.execute(self.users.update().where(u.account == self.source, u.id == uid).values(
                    password_hash=replacement))
                self._revoke(db, uid)
                self._audit(db, "password_changed", row.username, detail="All sessions revoked")
                return
        if isinstance(error, Denied):
            raise Forbidden()
        raise error

    def update(self, principal, uid, role=None, enabled=None):
        if ((role is None and enabled is None) or (role is not None and role not in ROLES)
                or (enabled is not None and type(enabled) is not bool)):
            raise ValueError("Specify a role or active status.")
        with self._write() as db:
            admin = self._require(db, principal, ("admin",))
            if uid == admin["id"]:
                # A different active admin must authorize each demotion or disable.
                raise Conflict("Administrators cannot edit their own access.")
            row = self._user(db, uid)
            if not row:
                raise LookupError()
            updated = dict(role=role or row.role, enabled=row.enabled if enabled is None else enabled)
            if row.role != updated["role"] or row.enabled != updated["enabled"]:
                u = self.users.c
                db.execute(self.users.update().where(u.id == uid, u.account == self.source).values(**updated))
                self._revoke(db, uid)
                self._audit(db, "user_updated", admin["username"], row.username,
                    f"{row.role} enabled={row.enabled} to {updated['role']} enabled={updated['enabled']}")
            return _public(self._user(db, uid))

    def list_users(self, principal):
        with transaction(self.engine, False) as db:
            self._require(db, principal, ("admin",))
            u = self.users.c
            query = select(u.id, u.username, u.role, u.enabled, u.created).where(
                u.account == self.source).order_by(u.username)
            return [_public(row) for row in db.execute(query)]

    def list_sessions(self, principal):
        with transaction(self.engine, False) as db:
            user = self._require(db, principal)
            u, s = self.users.c, self.sessions.c
            query = select(s.id, s.user_id, u.username, u.role, s.created, s.expires).select_from(
                self.sessions.join(self.users)).where(self._live(), u.enabled.is_(True)).order_by(s.created.desc())
            if user["role"] != "admin":
                query = query.where(s.user_id == user["id"])
            return [dict(row, current=row.id == user["session_id"], created=_stamp(row.created),
                         expires=_stamp(row.expires)) for row in db.execute(query).mappings()]

    def revoke(self, principal, sid):
        with self._write() as db:
            user = self._require(db, principal)
            s = self.sessions.c
            query = select(s.user_id).where(self._live(), s.id == sid)
            if user["role"] != "admin":
                query = query.where(s.user_id == user["id"])
            uid = db.execute(query).scalar_one_or_none()
            if uid is None:
                raise LookupError()
            self._revoke(db, uid, sid)
            self._audit(db, "session_revoked", user["username"], self._user(db, uid).username)
            return dict(revoked=True, current=user["session_id"] == sid)

    def list_history(self, principal):
        with transaction(self.engine, False) as db:
            self._require(db, principal, ("admin", "auditor"))
            h = self.history.c
            query = select(h.id, h.at, h.event, h.actor, h.target, h.detail).where(
                h.account == self.source).order_by(h.id.desc()).limit(100)
            return [dict(row, at=_stamp(row.at)) for row in db.execute(query).mappings()]
