"""PostgreSQL custom archives for a dedicated local Edge Desk database."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import subprocess
from uuid import uuid4

from sqlalchemy import create_engine, text

from edgedesk.trading.paper_store import database_engine


def connection():
    if os.getenv("EDGE_PG_HOST") not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("Use an explicit local PostgreSQL host for backup and recovery.")
    name = os.getenv("EDGE_PG_DATABASE", "")
    if not re.fullmatch("[A-Za-z_][A-Za-z0-9_-]{0,62}", name) or name in ("postgres","template0","template1"):
        raise ValueError("Specify a dedicated local Edge Desk database in EDGE_PG_DATABASE.")
    engine = database_engine()
    try:
        return engine.url
    finally:
        engine.dispose()


def _tool(tool, url, *options):
    directory = os.getenv("EDGE_PG_BIN")
    program = shutil.which(tool, path=directory)
    if not program:
        raise ValueError(f"Install {tool} and set EDGE_PG_BIN to its directory.")
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("PG", "EDGE_"))}
    env["PGPASSWORD"] = url.password
    args = [program, "--no-password", "--host", url.host, "--port", str(url.port),
            "--username", url.username, "--dbname", url.database, *options]
    result = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, timeout=1800)
    if result.returncode:
        raise RuntimeError(f"{tool} failed. Check client version, access and free disk space.")


def _schemas(engine):
    with engine.connect() as db:
        names = db.scalars(text("SELECT table_schema FROM information_schema.tables "
                               "WHERE table_name='edge_paper_accounts' ORDER BY table_schema")).all()
    if not names or any(not re.fullmatch(r"public|edge_team_[a-z0-9_-]+|edge_book_[a-f0-9]{32}", name)
                        for name in names):
        raise ValueError("Expected a dedicated Edge Desk database with recognized schemas.")
    return names


def dump(url, path):
    engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 6})
    try:
        _schemas(engine)
    finally:
        engine.dispose()
    _tool("pg_dump", url, "--format=custom", "--no-privileges", "--file", str(path))


@contextmanager
def _new_database(url, keep):
    # The caller has no way to supply an existing name or a DROP target.
    name = "edge_recovered_" + uuid4().hex
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT",
                          hide_parameters=True, connect_args={"connect_timeout": 6})
    try:
        with admin.connect() as db:
            db.exec_driver_sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
        completed = False
        try:
            yield url.set(database=name)
            completed = True
        finally:
            if not (keep and completed):
                with admin.connect() as db:
                    db.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        admin.dispose()


def recover(path, inspect_book, *, keep=False, expected=None):
    # Only restore an archive from your own trusted vault. A dump contains SQL.
    with _new_database(connection(), keep) as url:
        _tool("pg_restore", url, "--single-transaction", "--exit-on-error",
              "--no-owner", "--no-privileges", str(Path(path).resolve()))
        base = create_engine(url, hide_parameters=True)
        books, required = [], set()
        try:
            schemas = _schemas(base)
            for name in schemas:
                engine = create_engine(url, hide_parameters=True,
                                       connect_args={"options": "-csearch_path=" + name})
                try:
                    result, slots = inspect_book(engine)
                    required.update("edge_book_" + slot for slot in slots)
                    books.extend(result)
                finally:
                    engine.dispose()
        finally:
            base.dispose()
        if required.difference(schemas):
            raise ValueError("Restored database is missing an account schema.")
        if expected is not None and books != expected:
            raise ValueError("Recovered books differ from the verified snapshot.")
        return books, url.database if keep else None
