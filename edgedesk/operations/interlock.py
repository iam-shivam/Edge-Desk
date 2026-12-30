"""The OMS, settlement and delivery workers share a durable per-book interlock."""
from secrets import token_hex

from sqlalchemy import JSON, column, select, table

CONTROL = table("edge_recovery_control", column("account"), column("secret"), column("phase"),
                column("version"), column("target", JSON), column("maker"))
DECISIONS = table("edge_recovery_decisions", column("account"), column("version"),
                  column("actor"), column("action"), column("phase"), column("at"),
                  column("note"), column("checks", JSON), column("request_key"), column("fingerprint"))


def initialize(db, source):
    # Only brand-new books receive keys here. Never replace a missing control row on restart.
    db.execute(CONTROL.insert().values(account=source, secret=token_hex(32), phase="OPEN", version=0))


def held(db, source):
    # SQLite uses BEGIN IMMEDIATE. PostgreSQL share locks fence in-flight deliveries
    # without serializing unrelated consumers. Missing control rows fail closed.
    query = select(CONTROL.c.phase).where(CONTROL.c.account == source).with_for_update(read=True)
    return db.scalar(query) != "OPEN"


def require_open(db, source):
    if held(db, source):
        from edgedesk.trading.paper_store import Conflict
        raise Conflict("Recovery hold. Review the account in Reliability centre before resuming.")
