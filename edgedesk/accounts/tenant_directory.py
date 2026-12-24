"""A directory owned by the original team. Public slugs never select files or schemas."""
from datetime import datetime, timezone
from pathlib import Path
import re
import secrets

from sqlalchemy import MetaData, Table, create_engine, select, text

from edgedesk.accounts.identity_store import IdentityStore, USERNAME, provisioned
from edgedesk.trading.paper_store import Conflict, PaperStore, database_engine, transaction, now
from edgedesk.accounts.team_access import workspace_name

HOME = ("home", "main")


def route(org, account):
    return "/" if (org, account) == HOME else f"/w/{org}/{account}/"


class Directory:
    def __init__(self, identity, name, clock=now):
        self.clock = clock
        self.identity = identity
        self.engine, self.source = identity.engine, identity.source
        self.name = name

    def start(self):
        with self.identity._write() as db:
            meta = MetaData()
            self.orgs, self.books, self.history = [
                Table("edge_" + t, meta, autoload_with=db)
                for t in ("organizations", "workspace_books", "workspace_history")]
            if not self._org(db, "home"):
                # Keep every existing identity, key and journal in its original database.
                db.execute(self.orgs.insert().values(source=self.source, org="home", name=self.name, enabled=True))
                db.execute(self.books.insert().values(source=self.source, org="home", account="main",
                                                      name="Main account", slot=None, enabled=True))

    def _org(self, db, slug):
        t = self.orgs.c
        return db.execute(select(self.orgs).where(t.source == self.source, t.org == slug)).mappings().first()

    def _book(self, db, org, account):
        t = self.books.c
        return db.execute(select(self.books).where(t.source == self.source, t.org == org,
                                                   t.account == account)).mappings().first()

    def lookup(self, org, account):
        if (org, account) == HOME:
            return None
        with transaction(self.engine, False) as db:
            info = self._org(db, org)
            entry = self._book(db, org, account)
            if info and info["enabled"] and entry and entry["enabled"]:
                return entry["slot"]
        return None

    def close_accounts(self):
        """Return routing keys and effective availability, never account data."""
        o, b = self.orgs.c, self.books.c
        joined = self.books.join(self.orgs, (b.source == o.source) & (b.org == o.org))
        query = select(b.org, b.account, o.enabled, b.enabled).select_from(joined).where(
            b.source == self.source).order_by(b.org, b.account)
        with transaction(self.engine, False) as db:
            return {(org, account): bool(active and enabled)
                    for org, account, active, enabled in db.execute(query)}

    def describe(self, current, manage):
        manage = manage and current == HOME
        with transaction(self.engine, False) as db:
            oscope = select(self.orgs).where(self.orgs.c.source == self.source)
            bscope = select(self.books).where(self.books.c.source == self.source)
            if not manage:
                oscope = oscope.where(self.orgs.c.org == current[0])
                bscope = bscope.where(self.books.c.org == current[0], self.books.c.account == current[1])
            orgs = {r.org:dict(org=r.org, name=r.name, enabled=r.enabled, accounts=[])
                    for r in db.execute(oscope.order_by(self.orgs.c.org))}
            selected = None
            for row in db.execute(bscope.order_by(self.books.c.org, self.books.c.account)):
                org = orgs.get(row.org)
                if org is None:
                    continue
                record = dict(org=row.org, org_name=org["name"], account=row.account,
                              name=row.name, enabled=row.enabled, url=route(row.org, row.account))
                org["accounts"].append(record)
                if current == (row.org, row.account):
                    selected = record
            if not selected:
                raise LookupError("Account unavailable.")
            history = []
            if manage:
                h = self.history.c
                history = [dict(r) for r in db.execute(select(h.at, h.actor, h.action, h.org, h.account)
                           .where(h.source == self.source).order_by(h.id.desc()).limit(100)).mappings()]
        return dict(source=self.source, storage=self.engine.dialect.name, can_manage=manage,
                    current=selected, organizations=list(orgs.values()), history=history)

    def account_engine(self, slot, *, create=False):
        if not isinstance(slot, str) or not re.fullmatch("[a-f0-9]{32}", slot):
            raise ValueError("Invalid account directory entry.")
        if self.engine.dialect.name == "sqlite":
            filename = self.engine.url.database
            if not filename or filename == ":memory:":
                raise ValueError("Use file-backed SQLite for additional accounts.")
            root = Path(filename).resolve().parent / "accounts"
            path = root / (slot + ".sqlite3")
            if root.is_symlink() or path.is_symlink() or (path.exists() if create else not path.is_file()):
                raise LookupError("Account storage unavailable. Check the database backup.")
            return database_engine(path)
        schema = "edge_book_" + slot
        with self.engine.begin() as db:
            if create:
                db.exec_driver_sql('CREATE SCHEMA "' + schema + '"')
            elif not db.scalar(text("SELECT to_regnamespace(:schema)"), {"schema":schema}):
                raise LookupError("Account storage unavailable. Check the database backup.")
        return create_engine(self.engine.url, pool_pre_ping=True, hide_parameters=True,
                             connect_args={"options":"-csearch_path=" + schema, "connect_timeout":6})

    def _audit(self, db, principal, action, org, account):
        db.execute(self.history.insert().values(source=self.source, actor=principal["username"],
                   at=datetime.now(timezone.utc).isoformat(), action=action, org=org, account=account))

    def add(self, principal, org, account, name, username, password):
        """Initialize storage before publishing its route. Never attach an existing orphan."""
        creating_org = account is None
        account = "main" if creating_org else workspace_name(account)
        workspace_name(org)
        if not re.fullmatch(USERNAME, username) or len(name.strip()) < 2 or not name.isprintable():
            raise ValueError("Use a valid administrator username and printable account name.")
        if not 12 <= len(password) <= 128 or not password.strip():
            raise ValueError("Choose a password of 12 to 128 characters.")
        with self.identity._write() as db:
            actor = self.identity._require(db, principal, ("admin",))
            existing = self._org(db, org)
            if creating_org and existing:
                raise Conflict("Organization already exists.")
            if not creating_org and (not existing or not existing["enabled"]):
                raise Conflict("Select an active organization.")
            if self._book(db, org, account):
                raise Conflict("Account already exists.")
            slot = secrets.token_hex(16)
            engine = self.account_engine(slot, create=True)
            try:
                PaperStore(engine, self.source, clock=self.clock).start()
                members = IdentityStore(engine, self.source, secrets.token_bytes(48))
                members.start()
                members.bootstrap(username, password)
            finally:
                engine.dispose()
            if creating_org:
                db.execute(self.orgs.insert().values(source=self.source, org=org, name=name.strip(), enabled=True))
            db.execute(self.books.insert().values(source=self.source, org=org, account=account,
                       name="Main account" if creating_org else name.strip(), slot=slot, enabled=True))
            self._audit(db, actor, "Organization created" if creating_org else "Account created", org, account)

    def status(self, principal, org, account, enabled):
        if org == HOME[0] and account in (None, HOME[1]):
            raise Conflict("The home organization and its main account must stay available.")
        with self.identity._write() as db:
            actor = self.identity._require(db, principal, ("admin",))
            obj = self._org(db, org) if account is None else self._book(db, org, account)
            if not obj:
                raise LookupError("Workspace unavailable.")
            if obj["enabled"] == enabled:
                return
            target = self.orgs if account is None else self.books
            match = (target.c.source == self.source) & (target.c.org == org)
            if account is not None:
                match &= target.c.account == account
            db.execute(target.update().where(match).values(enabled=enabled))
            self._audit(db, actor, "Resumed" if enabled else "Suspended", org, account)

    def open_book(self, slot):
        engine = self.account_engine(slot)
        try:
            if not provisioned(engine, self.source):
                raise LookupError("Account enrollment missing. Restore a verified backup.")
            return PaperStore(engine, self.source, clock=self.clock)
        except BaseException:
            engine.dispose()
            raise
