"""Verified Edge Desk backups. Only the local operator CLI can create or restore one."""
import argparse
from contextlib import closing
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from subprocess import TimeoutExpired
from time import monotonic, time
from uuid import uuid4

from sqlalchemy import MetaData, Table, URL, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.operations import recovery_pg
from edgedesk.operations.outbox import _digest, _metadata
from edgedesk.paths import ROOT
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.trading.paper_store import PaperStore, database_engine

SLOT = re.compile("[a-f0-9]{32}")
NAME = re.compile(r"[a-zA-Z0-9_-]{1,100}\.sqlite3")
FORMAT = "edgedesk-backup-1"


def vault():
    return Path(os.environ.get("EDGE_BACKUP_DIR") or ROOT / "local" / "backups")


def _binding(url):
    if url.get_backend_name() == "sqlite":
        value = os.path.normcase(str(Path(url.database).resolve()))
    else:
        value = f"postgresql/{url.host}/{url.port}/{url.database}"
    return sha256(value.encode()).hexdigest()[:32]


def _hash(path):
    with path.open("rb") as f:
        return sha256_stream(f)


def sha256_stream(stream):
    digest = sha256()
    for chunk in iter(lambda:stream.read(1024*1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _json(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())


def _slots(db):
    slots = sorted(db.scalars(text("SELECT slot FROM edge_workspace_books WHERE slot IS NOT NULL")))
    if not all(SLOT.fullmatch(s) for s in slots):
        raise ValueError("Invalid workspace slot.")
    return slots


def inspect_book(engine):
    """Inspect an isolated copy without running app startup, feeds, migrations or workers."""
    with engine.connect() as db:
        if engine.dialect.name == "sqlite":
            if db.exec_driver_sql("PRAGMA integrity_check").scalars().all() != ["ok"]:
                raise ValueError("SQLite integrity check failed.")
            if db.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise ValueError("SQLite foreign key check failed.")
        version = db.scalar(text("SELECT version_num FROM edge_paper_version"))
        slots = _slots(db)
        sources = db.scalars(text("SELECT account FROM edge_paper_accounts ORDER BY account")).all()
        if not sources or not version:
            raise ValueError("Expected an initialized Edge Desk database.")
        # Older backups predate the optional FIX tables. Validate every active
        # checkpoint in newer books without starting a session or writing data.
        from edgedesk.trading.fix_store import Book, sessions, frames
        schema = set(inspect(db).get_table_names())
        if {sessions.name, frames.name} & schema:
            if not {sessions.name, frames.name} <= schema:
                raise ValueError("Incomplete FIX schema.")
            for row in db.execute(select(sessions)).mappings():
                Book.load(db, (row["account"], row["owner"]), row)
        meta = MetaData()
        accounts, events, postings, queue, audit = [
            Table("edge_" + name, meta, autoload_with=db, resolve_fks=False)
            for name in ("paper_accounts","paper_events","paper_postings","outbox_events","outbox_audit")]
        joined = queue.outerjoin(audit, (queue.c.event_id == audit.c.event_id) &
                                 (queue.c.account == audit.c.account))
        stmt = select(queue, audit.c.fingerprint.label("recorded"), audit.c.cash_delta,
                      audit.c.book, audit.c.sequence.label("audit_sequence")).select_from(joined)
        for item in db.execute(stmt).mappings():
            if item["fingerprint"] != _digest(item):
                raise ValueError("Outbox fingerprint mismatch.")
            if item["recorded"] is not None:
                if (item["recorded"] != item["fingerprint"] or item["sequence"] != item["audit_sequence"]
                        or _metadata(item["payload"]) != (item["book"], item["cash_delta"])):
                    raise ValueError("Outbox projection mismatch.")
            elif item["status"] == "delivered":
                raise ValueError("A delivered event has no audit record.")
    results = []
    for source in sources:
        book = PaperStore(engine, source)
        book.accounts, book.events, book.postings = accounts, events, postings
        ledger = book.reconcile()
        post = PostTradeStore(engine, source)
        post.start()
        report = post.read(book)
        if not ledger["ok"] or not report["audit"]["ok"]:
            raise ValueError("Paper or settlement replay failed.")
        results.append(dict(schema=version, revision=ledger["revision"], postings=ledger["postings"],
                            settlement_version=report["version"]))
    return results, slots


def _copy_sqlite(source, dest):
    if not source.is_file() or source.is_symlink():
        raise ValueError("Missing or linked SQLite book. Check the selected workspace.")
    deadline = monotonic()+300
    def progress(status, remaining, total):
        if monotonic() >= deadline:
            raise TimeoutError("SQLite backup timed out. Quiesce the source and retry.")
    with closing(sqlite3.connect(source.absolute().as_uri()+"?mode=ro", uri=True)) as db, \
            closing(sqlite3.connect(dest)) as out:
        db.backup(out, pages=256, progress=progress)
        out.execute("PRAGMA journal_mode=DELETE").fetchone()
        return [r[0] for r in out.execute(
            "SELECT slot FROM edge_workspace_books WHERE slot IS NOT NULL ORDER BY slot")]


def _sqlite_snapshot(source, folder):
    if not NAME.fullmatch(source.name):
        raise ValueError("Use a local .sqlite3 book with a simple filename.")
    slots = _copy_sqlite(source, folder / source.name)
    if slots:
        if (source.parent / "accounts").is_symlink():
            raise ValueError("Account storage cannot be linked.")
        (folder / "accounts").mkdir()
    for slot in slots:
        if not SLOT.fullmatch(slot):
            raise ValueError("Invalid workspace slot.")
        relative = Path("accounts") / (slot + ".sqlite3")
        _copy_sqlite(source.parent / relative, folder / relative)
    return [source.name] + ["accounts/"+s+".sqlite3" for s in slots]


def _validate_names(data):
    files = data["files"]
    if data["format"] != FORMAT or not files or not isinstance(files, list):
        raise ValueError("Unrecognized backup manifest.")
    names = [f["name"] for f in files]
    if data["backend"] == "sqlite":
        if (not NAME.fullmatch(names[0]) or len(set(names)) != len(names)
                or any(not re.fullmatch(r"accounts/[a-f0-9]{32}\.sqlite3", n) for n in names[1:])):
            raise ValueError("Invalid SQLite file list.")
    elif data["backend"] != "postgresql" or names != ["database.dump"]:
        raise ValueError("Invalid backup type.")
    return names


def _recover(folder, manifest, *, target=None, keep_pg=False):
    names = _validate_names(manifest)
    expected = manifest.get("books")
    if (target and manifest["backend"] != "sqlite") or (keep_pg and manifest["backend"] != "postgresql"):
        raise ValueError("Destination does not match the backup format.")
    if target is not None and (target.exists() or target.is_symlink()):
        raise ValueError("Choose a new restore directory. Existing data is never replaced.")
    # Stage and hash the exact bytes to be opened, including the database dump.
    with TemporaryDirectory(prefix="edge-restore-") as workspace:
        root = Path(workspace)
        for item in manifest["files"]:
            src = folder / item["name"]
            if src.is_symlink() or src.parent.is_symlink() or not src.is_file():
                raise ValueError("Missing or linked archive file.")
            dest = root / item["name"]
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(src, dest)
            if dest.stat().st_size != item["bytes"] or _hash(dest) != item["sha256"]:
                raise ValueError("Backup checksum mismatch.")
        if manifest["backend"] == "postgresql":
            return recovery_pg.recover(root / names[0], inspect_book, keep=keep_pg, expected=expected)
        results = []
        for i, name in enumerate(names):
            engine = database_engine(root / name)
            try:
                details, slots = inspect_book(engine)
                if i == 0 and names[1:] != ["accounts/"+s+".sqlite3" for s in slots]:
                    raise ValueError("The account directory and backup file list differ.")
                results.extend(details)
            finally:
                engine.dispose()
                if os.name == "nt":
                    gc.collect()
        if expected is not None and expected != results:
            raise ValueError("Replayed books differ from the verified snapshot.")
        if target is not None:
            shutil.copytree(root, target)
            for item in manifest["files"]:
                if _hash(target / item["name"]) != item["sha256"]:
                    raise ValueError("The destination failed verification. Do not switch over.")
        return results, None


def backup(source=None, *, postgres=False, directory=None):
    """Publish a completed receipt only after a separate restore passes all checks."""
    if postgres and source is not None:
        raise ValueError("Select SQLite or PostgreSQL.")
    if postgres:
        url = recovery_pg.connection()
    else:
        source = Path(source or ROOT / "local" / "paperdesk.sqlite3")
        if not source.is_file() or source.is_symlink():
            raise ValueError("Start the paper app once or specify an existing SQLite book.")
        url = URL.create("sqlite", database=str(source))
    directory = Path(directory or vault()).resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    ident = uuid4().hex
    started = time()
    with TemporaryDirectory(dir=directory, prefix=".building-") as work:
        stage = Path(work)
        if postgres:
            names = ["database.dump"]
            recovery_pg.dump(url, stage / names[0])
        else:
            names = _sqlite_snapshot(source, stage)
        data = dict(format=FORMAT, backend=url.get_backend_name(), started=started, id=ident,
                    files=[dict(name=name, bytes=(stage/name).stat().st_size, sha256=_hash(stage/name))
                           for name in names])
        timer = monotonic()
        data["books"], _ = _recover(stage, data)
        data.update(verified=time(), verify_seconds=round(monotonic()-timer, 4))
        _json(stage / "manifest.json", data)
        folder = directory / ident
        stage.rename(folder)
    # Only this per-store receipt is polled by the API. No database or dump is opened on a scrape.
    receipt = directory / ("latest-" + _binding(url) + ".json")
    temp = directory / (ident + ".tmp")
    _json(temp, dict(id=ident, digest=_hash(folder / "manifest.json")))
    temp.replace(receipt)
    return folder


def read_status(url):
    result = dict(verified=False)
    try:
        directory = vault()
        latest = directory / ("latest-" + _binding(url) + ".json")
        if latest.stat().st_size > 1024:
            return result
        pointer = json.loads(latest.read_text("utf8"))
        if not SLOT.fullmatch(pointer["id"]):
            return result
        folder = directory / pointer["id"]
        manifest = folder / "manifest.json"
        if manifest.stat().st_size > 1048576 or _hash(manifest) != pointer["digest"]:
            return result
        info = json.loads(manifest.read_text("utf8"))
        names = _validate_names(info)
        if info["id"] != pointer["id"] or any((folder / f["name"]).stat().st_size != f["bytes"]
                                              for f in info["files"]):
            return result
        started, end, seconds = info["started"], info["verified"], info["verify_seconds"]
        if not (0 < started <= end <= time() and 0 <= seconds < 10**8):
            return result
        return dict(verified=True, timestamp=end, age_seconds=round(time()-started, 2),
                    verify_seconds=seconds, files=len(names), bytes=sum(f["bytes"] for f in info["files"]))
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return result


def restore(folder, *, target=None, keep_pg=False, postgres=False):
    """Verify by default. An explicit target or keep_pg retains the recovered copy."""
    timer = monotonic()
    folder = Path(folder)
    data = json.loads((folder / "manifest.json").read_text("utf8"))
    if (data["backend"] == "postgresql") != (postgres or keep_pg):
        raise ValueError("Confirm a trusted PostgreSQL archive with --postgres. Use no flag for SQLite.")
    if not data["books"]:
        raise ValueError("Missing verified book records.")
    books, db = _recover(folder, data, target=Path(target) if target is not None else None, keep_pg=keep_pg)
    return dict(ok=True, books=books, database=db, restore_seconds=round(monotonic()-timer, 4))


def drill():
    """Demonstrate both recovery and the limit of the last backup, without a live database."""
    with TemporaryDirectory(prefix="edge-drill-") as directory:
        root = Path(directory)
        path = root / "paperdesk.sqlite3"
        order = dict(action="order", symbol="INFY", side="BUY", kind="MARKET", qty=1)
        source = database_engine(path)
        try:
            book = PaperStore(source)
            book.start()
            posted = book.submit("original", order)
            if not posted["accepted"]:
                raise RuntimeError("Seed order failed.")
            saved = book.read()
            archive = backup(path, directory=root / "vault")
            book.submit("after-snapshot", dict(action="tick", symbol="INFY", price=132000, volume=20))
            latest = book.read()["revision"]
        finally:
            source.dispose()
        # The live book is closed. Recovery uses only the saved archive.
        start = monotonic()
        recovered = root / "restored"
        result = restore(archive, target=recovered)
        engine = database_engine(recovered / path.name)
        try:
            other = PaperStore(engine)
            other.start()
            replay = other.submit("original", order)
            revision = other.read()["revision"]
            if (not replay["replayed"] or revision != saved["revision"] or
                    replay["account"]["summary"]["cash"] != saved["account"]["summary"]["cash"] or
                    not other.reconcile()["ok"]):
                raise RuntimeError("Recovery failed. Do not promote the copy.")
            from edgedesk.operations.outbox import Outbox
            queue = Outbox(engine, "demo")
            queue.start()
            for _ in range(queue.overview()["total"]):
                queue.process_one()
            summary = queue.overview()
            if (summary["counts"]["delivered"] != summary["total"] or
                    summary["cash"]["paper"] != saved["account"]["summary"]["cash"]):
                raise RuntimeError("Delivery audit did not match the recovered cash.")
            return dict(ok=True, simulated=True, restored_revision=revision,
                        latest_revision=latest, missing_decisions=latest-revision,
                        restore_seconds=result["restore_seconds"],
                        validated_restart_seconds=round(monotonic()-start, 4),
                        duplicate_prevented=True, indexed=summary["indexed"])
        finally:
            engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("drill", help="rehearse on disposable paper data")
    save = actions.add_parser("backup")
    select_source = save.add_mutually_exclusive_group()
    select_source.add_argument("--sqlite", type=Path, help="existing paper or team .sqlite3 file")
    select_source.add_argument("--postgres", action="store_true", help="dedicated local EDGE_PG_DATABASE")
    save.add_argument("--vault", type=Path)
    check = actions.add_parser("verify")
    check.add_argument("folder", type=Path)
    check.add_argument("--postgres", action="store_true", help="only for a trusted local pg_dump archive")
    load = actions.add_parser("restore")
    load.add_argument("folder", type=Path)
    destination = load.add_mutually_exclusive_group(required=True)
    destination.add_argument("--target", type=Path, help="new directory for SQLite")
    destination.add_argument("--postgres", action="store_true", help="restore trusted dump to a NEW database")
    args = parser.parse_args(argv)
    try:
        if args.action == "drill":
            result = drill()
        elif args.action == "backup":
            if os.getenv("EDGE_PG_HOST") and not args.postgres and not args.sqlite:
                parser.error("Select --postgres or specify --sqlite explicitly.")
            folder = backup(args.sqlite, postgres=args.postgres, directory=args.vault)
            result = dict(ok=True, verified=True, folder=str(folder))
        elif args.action == "verify":
            result = restore(args.folder, postgres=args.postgres)
        else:
            result = restore(args.folder, target=args.target, keep_pg=args.postgres)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, SQLAlchemyError,
            sqlite3.Error, TimeoutExpired) as exc:
        parser.exit(1, f"Recovery stopped ({type(exc).__name__}). Check paths, permissions, tools and backup integrity. "
                    "Do not switch to an unverified copy.\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
