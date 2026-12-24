"""One local, headless sweep of existing paper books. No web server or price feed."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
import secrets

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.settlement.close_supervisor import CloseSupervisor
from edgedesk.settlement.daily_close import DailyClose
from edgedesk.accounts.identity_store import IdentityStore, provisioned
from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.accounts import team_access
from edgedesk.accounts.tenant_directory import Directory


def run(book, workspace=None, *, include_entitlements=False):
    """For a stopped installation. Use the same scheduler and account policy as FastAPI."""
    engine = book.engine
    if book.dialect == "sqlite" and not Path(engine.url.database).is_file():
        raise ValueError("Initialize the selected book in Edge Desk first.")
    with engine.connect() as db:
        present = db.scalar(text("SELECT 1 FROM edge_paper_accounts WHERE account=:account"),
                            {"account":book.source})
    if not present:
        raise ValueError("Initialize this source in Edge Desk first.")
    if workspace is not None:
        if not provisioned(engine, book.source):
            raise ValueError("Enroll the team administrator before running daily close.")
    else:
        team_access.personal_check(engine)
    book.start()
    identity, directory = None, None
    if workspace is not None:
        identity = IdentityStore(engine, book.source, secrets.token_bytes(48))
        identity.start()
        directory = Directory(identity, workspace, book.clock)
        directory.start()
    settlement = PostTradeStore(engine, book.source)
    settlement.start()
    daily = DailyClose(book, settlement, identity)
    daily.start()
    if include_entitlements:
        from edgedesk.settlement.servicing_store import ServicingStore
        daily.servicing = ServicingStore(book, settlement, identity)
        daily.servicing.start()
    supervisor = CloseSupervisor(daily, book.clock, directory)
    asyncio.run(supervisor.scan())
    result = supervisor.describe(True)
    jobs = Counter(r["status"] for r in result["accounts"])
    return dict(checked_at=result["supervisor"]["last_scan"], accounts=len(result["accounts"]),
                status=dict(jobs), needs_attention=bool(jobs["unavailable"] or jobs["failed"]))


def main():
    parser = argparse.ArgumentParser(description="Check today's audit schedule once with the web server stopped.")
    parser.add_argument("--team", action="store_true", help="Include the selected team and its active books")
    parser.add_argument("--workspace", default="default")
    parser.add_argument("--include-entitlements", action="store_true",
                        help="Also freeze record dates and process previously approved paper benefits")
    parser.add_argument("--source", choices=("demo", "public", "monetry", "kite"), default="demo")
    args = parser.parse_args()
    if not args.team and args.workspace != "default":
        parser.error("A named workspace requires --team.")
    try:
        engine = team_access.workspace_engine(args.workspace) if args.team else database_engine()
        try:
            result = run(PaperStore(engine, args.source), args.workspace if args.team else None,
                         include_entitlements=args.include_entitlements)
        finally:
            engine.dispose()
    except (SQLAlchemyError, RuntimeError, ValueError, LookupError):
        parser.error("Cannot run close. Check the selected source, initialized book, permissions and storage.")
    print(json.dumps(result, sort_keys=True))
    return 1 if result["needs_attention"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
