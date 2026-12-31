"""Transactional, workspace-local FIX checkpoints. No connection to a live account."""
from hashlib import sha256
import json
from pathlib import Path
from time import time
from uuid import uuid4

from sqlalchemy import and_, inspect, select
from sqlalchemy.dialects import postgresql, sqlite

from edgedesk.trading.fix_gateway import Session
from edgedesk.trading.fix_schema import metadata, sessions, frames
from edgedesk.trading.paper_store import transaction, database_engine


class Damaged(ValueError):
    """Never replace unreadable financial state with a fresh empty book."""


def checksum(scope, revision, body, entries):
    data = json.dumps([scope, revision, body, entries], sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode("utf8")).hexdigest()


class Book:
    def __init__(self):
        self.revision = 0
        self.reset()

    def reset(self):
        self.epoch = uuid4().hex
        self.id = uuid4().hex   # Browser lease. Changing it cannot destroy a FIX session.
        self.session = Session()
        self.seen = {}
        self.touched = int(time())
        self.restarts = 0
        self.process = ""

    def dump(self):
        return dict(epoch=self.epoch, lease=self.id, seen=self.seen, touched=self.touched,
                    session=self.session.checkpoint(), count=len(self.session.frames),
                    process=self.process, restarts=self.restarts)

    @classmethod
    def load(cls, db, scope, row):
        try:
            body = row["body"]
            entries = []
            where = and_(frames.c.account == scope[0], frames.c.owner == scope[1],
                         frames.c.epoch == body["epoch"])
            for ordinal, direction, frame in db.execute(select(
                    frames.c.ordinal, frames.c.direction, frames.c.frame).where(where).order_by(frames.c.ordinal)):
                if ordinal != len(entries)+1:
                    raise Damaged("Missing FIX frame.")
                entries.append((direction, frame))
            if (len(entries) != body["count"] or
                    checksum(scope, row["revision"], body, entries) != row["digest"]):
                raise Damaged("Checkpoint and journal differ.")
            book = cls.__new__(cls)
            book.revision = row["revision"]
            book.id, book.epoch = body["lease"], body["epoch"]
            book.seen, book.touched = body["seen"], body["touched"]
            book.process, book.restarts = body["process"], body["restarts"]
            book.session = Session.restore(body["session"], entries)
            return book
        except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as exc:
            raise Damaged("Cannot verify FIX checkpoint and journal.") from exc


class Store:
    def __init__(self, engine, account, *, publish=None):
        self.engine, self.account = engine, account
        self.publish = publish

    def revision(self, owner):
        with transaction(self.engine, False) as db:
            return db.scalar(select(sessions.c.revision).where(
                sessions.c.account == self.account, sessions.c.owner == owner)) or 0

    def read(self, owner):
        """A consistent, non-creating read for previews and drop-copy subscribers."""
        with transaction(self.engine, False) as db:
            stmt = select(sessions).where(sessions.c.account == self.account, sessions.c.owner == owner)
            if db.dialect.name == "postgresql":
                stmt = stmt.with_for_update(read=True)
            row = db.execute(stmt).mappings().first()
            return Book.load(db, (self.account, owner), row) if row else None

    def run(self, owner, change):
        """Lock the logical session until state, responses and dedup keys commit together."""
        scope = (self.account, owner)
        with transaction(self.engine) as db:
            where = and_(sessions.c.account == self.account, sessions.c.owner == owner)
            stmt = select(sessions).where(where)
            if db.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            row = db.execute(stmt).mappings().first()
            if row is None:
                initial = Book().dump()
                dialect = postgresql if db.dialect.name == "postgresql" else sqlite
                db.execute(dialect.insert(sessions).values(account=scope[0], owner=owner, revision=0,
                           body=initial, digest=checksum(scope, 0, initial, [])).on_conflict_do_nothing())
                row = db.execute(stmt).mappings().one()
            book = Book.load(db, scope, row)
            epoch, offset = book.epoch, len(book.session.frames)
            original = book.session
            result = change(book)
            if self.publish:
                # A reset replaces book.session. Preserve the outgoing epoch for clearing.
                self.publish(db, scope, epoch, original)
            body, entries = book.dump(), book.session.frames
            if epoch != book.epoch:
                offset = 0  # Prior epochs remain archived.
            if checksum(scope, book.revision, body, entries) != row["digest"]:
                if len(entries) > offset:
                    db.execute(frames.insert(), [
                        dict(account=scope[0], owner=owner, epoch=book.epoch, ordinal=i,
                             direction=direction, frame=raw)
                        for i,(direction,raw) in enumerate(entries[offset:], offset+1)])
                book.revision += 1
                db.execute(sessions.update().where(where).values(revision=book.revision,
                           body=body, digest=checksum(scope, book.revision, body, entries)))
        return book, result


def private_store(filename):
    """Dedicated SQLite journal for the optional single-peer TCP simulator."""
    path = Path(filename)
    if path.suffix != ".sqlite3" or path.is_symlink():
        raise ValueError("Use a dedicated .sqlite3 file.")
    engine = database_engine(path)
    try:
        with transaction(engine) as db:
            expected = set(metadata.tables)
            existing = set(inspect(db).get_table_names())
            if existing and existing != expected:
                raise ValueError("Choose an empty or dedicated FIX database.")
            if not existing:
                metadata.create_all(db)
    except Exception:
        engine.dispose()
        raise
    return Store(engine, "standalone")
