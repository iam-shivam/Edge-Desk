"""Controls shared by the loopback host, interactive setup and test clients."""
from getpass import getpass, GetPassWarning
import os
import re
import secrets
import warnings

from sqlalchemy import create_engine, text

from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.paths import ROOT

AUTH = "/api/v1/auth"
QUEUE = "/api/v1/approvals"
ALL = frozenset(("admin", "trader", "risk", "analyst", "auditor"))
BOOK = ALL - {"analyst"}
RESEARCH = ALL - {"auditor"}
CONTROL = frozenset(("admin", "risk"))
MONITOR = CONTROL | {"auditor"}
TRADE = frozenset(("admin", "trader"))
SETTLE = CONTROL | {"trader"}
PROTECTED = frozenset((
    "/api/v1/paper/limits", "/api/v1/posttrade/adjust", "/api/v1/posttrade/action",
    "/api/v1/posttrade/settle", "/api/v1/posttrade/calendar",
))
# Explicit allow lists. Registering a new route alone does not make it available.
READ = {
    "/api/v1/paper/accounting": TRADE,
    "/api/v1/paper/lifecycle": TRADE,
    "/api/v1/paper/margin": TRADE,
    "/api/v1/paper/fix": TRADE,
    "/api/v1/paper/fix/revision": TRADE,
    "/api/v1/paper/fix/drop-copy": TRADE,
    "/api/v1/paper/fix/clearing": TRADE,
    "/api/v1/paper/surveillance/model": MONITOR, "/api/v1/paper/surveillance/audit": MONITOR,
    "/api/v1/paper/liquidity": BOOK, "/api/v1/paper/surveillance": MONITOR,
    "/api/v1/paper/routing": BOOK, "/api/v1/paper/routing/replay": BOOK,
    "/api/v1/paper/routing/verify": BOOK,
    "/api/v1/paper/algorithms": BOOK,
    "/api/v1/paper/recovery": BOOK, "/api/v1/paper/recovery/verify": BOOK,
    "/api/v1/paper/execution-quality": BOOK,
    "/api/v1/paper/depth": BOOK,
    "/api/v1/corporate-actions": BOOK, "/api/v1/nav": BOOK,
    "/api/v1/trades": BOOK,
    "/api/v1/daily-close": BOOK, "/api/v1/cases": BOOK,
    "/api/v1/keys": ALL, "/api/v1/usage": ALL, "/api/v1/workspaces": ALL,
    "/api/v1/ops/overview": MONITOR, "/api/v1/ops/metrics": MONITOR,
    "/api/v1/ops/events": MONITOR,
    "/api/v1/ops/resilience": MONITOR,
    "/api/v1/ops/deployments": MONITOR,
    "/api/v1/ops/canary": MONITOR,
    "/api/v1/ops/governance": MONITOR,
    "/api/v1/ops/resilience/receipt": CONTROL,
    "/api/state": ALL, "/api/health": ALL, "/api/nse": ALL,
    "/api/v1/paper": BOOK, "/api/v1/paper/reconcile": BOOK,
    "/api/v1/posttrade": BOOK, "/api/v1/stream": BOOK, QUEUE: BOOK,
    "/api/v1/risk": BOOK, "/api/v1/replay": ALL, "/api/v1/experiments": ALL,
    AUTH + "/history": {"admin", "auditor"}, AUTH + "/users": {"admin"},
    AUTH + "/sessions": ALL,
}
WRITE = {
    "/api/v1/paper/accounting": TRADE,
    "/api/v1/paper/lifecycle": TRADE,
    "/api/v1/paper/margin": TRADE, "/api/v1/paper/margin/preview": TRADE,
    "/api/v1/paper/fix": TRADE, "/api/v1/paper/fix/probe": TRADE,
    "/api/v1/paper/fix/recovery": TRADE,
    "/api/v1/paper/fix/preview": TRADE,
    "/api/v1/paper/fix/clearing": TRADE, "/api/v1/paper/fix/clearing/preview": TRADE,
    "/api/v1/ops/governance/decision": CONTROL,
    "/api/v1/paper/surveillance/policy": CONTROL,
    "/api/v1/paper/liquidity": SETTLE, "/api/v1/paper/surveillance/review": CONTROL,
    "/api/v1/paper/routing": TRADE, "/api/v1/paper/routing/preview": BOOK,
    "/api/v1/paper/routing/mode": CONTROL,
    "/api/v1/paper/algorithms": TRADE, "/api/v1/paper/algorithms/control": TRADE,
    "/api/v1/paper/algorithms/benchmark": BOOK,
    "/api/v1/paper/recovery/drill": CONTROL,
    "/api/v1/paper/exchange": TRADE,
    "/api/v1/corporate-actions/import": SETTLE,
    "/api/v1/nav/preview": BOOK, "/api/v1/nav/snapshot": CONTROL,
    "/api/v1/trades/settings": CONTROL,
    "/api/v1/trades/preview": SETTLE, "/api/v1/trades/import": SETTLE,
    "/api/v1/daily-close/policy": CONTROL, "/api/v1/daily-close/retry": CONTROL,
    "/api/v1/cases/import": SETTLE,
    "/api/v1/keys": ALL, "/api/v1/usage/limits": {"admin"},
    "/api/v1/workspaces/organizations": {"admin"}, "/api/v1/workspaces/accounts": {"admin"},
    "/api/v1/workspaces/status": {"admin"},
    AUTH + "/password": ALL, AUTH + "/revoke": ALL, AUTH + "/users": {"admin"},
    "/api/v1/paper/order": TRADE, "/api/v1/paper/cancel": TRADE, "/api/v1/paper/tick": TRADE,
    "/api/v1/paper/halt": SETTLE, "/api/v1/paper/statement": BOOK,
    "/api/v1/posttrade/statement": CONTROL, "/api/v1/posttrade/audit": CONTROL,
    "/api/v1/derivatives/price": ALL, "/api/v1/derivatives/chain": ALL,
    "/api/v1/risk/portfolios": CONTROL, "/api/v1/risk/retry": CONTROL,
    "/api/v1/replay/open": RESEARCH, "/api/v1/replay/close": RESEARCH,
    "/api/v1/replay/frame": RESEARCH, "/api/v1/replay/restore": RESEARCH,
    "/api/v1/replay/save": RESEARCH, "/api/v1/experiments": RESEARCH,
    QUEUE: SETTLE,
}


def permitted(method, path, role):
    if method == "GET":
        if re.fullmatch(r"/api/v1/nav/snapshots/[1-9][0-9]*", path):
            return role in BOOK
        if re.fullmatch(r"/api/v1/trades/batches/[1-9][0-9]*", path):
            return role in BOOK
        if re.fullmatch(r"/api/v1/ops/events/[0-9a-f]{32}", path):
            return role in MONITOR
        if re.fullmatch(r"/api/v1/experiments/[0-9]+(/audit)?", path):
            return role in ALL
        if re.fullmatch(r"/api/v1/risk/portfolios/[0-9]+", path):
            return role in BOOK
        return role in READ.get(path, ())
    if method == "POST":
        if path == "/api/v1/ops/resilience/decision":
            return role in CONTROL
        if re.fullmatch(r"/api/v1/corporate-actions/[1-9][0-9]*/(amend|freeze|reconcile)", path):
            return role in SETTLE
        if re.fullmatch(r"/api/v1/corporate-actions/[1-9][0-9]*/(approve|return|cancel|process)", path):
            return role in CONTROL
        if re.fullmatch(r"/api/v1/cases/[1-9][0-9]*/(assign|note|submit)", path):
            return role in SETTLE
        if re.fullmatch(r"/api/v1/cases/[1-9][0-9]*/(review|reopen)", path):
            return role in CONTROL
        if re.fullmatch(r"/api/v1/keys/[1-9][0-9]*/(rotate|revoke)", path):
            return role in ALL
        if re.fullmatch(r"/api/v1/ops/events/[0-9a-f]{32}/(retry|replay)", path):
            return role in CONTROL
        if re.fullmatch(AUTH + r"/users/[0-9]+", path):
            return role == "admin"
        if re.fullmatch(QUEUE + r"/[0-9]+/(approve|reject)", path):
            return role in CONTROL
        if re.fullmatch(QUEUE + r"/[0-9]+/cancel", path):
            return role in SETTLE
        if re.fullmatch(r"/api/v1/experiments/[0-9]+/(cancel|retry|rerun)", path):
            return role in RESEARCH
        return role in WRITE.get(path, ())
    return False


def workspace_name(name):
    if not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9_]{0,23}", name):
        raise ValueError("Use a lowercase workspace name starting with a letter, up to 24 letters, digits or underscores.")
    return name


def workspace_engine(name, *, initialize=False):
    """One local database or PostgreSQL schema per named team. Never fall back to personal data."""
    name = workspace_name(name)
    if not any(k.startswith("EDGE_PG_") for k in os.environ):
        return database_engine(ROOT / "local" / ("team-" + name + ".sqlite3"))
    base = database_engine()
    schema = "edge_team_" + name
    try:
        with base.begin() as db:
            found = db.execute(text("SELECT to_regnamespace(:name)"), {"name": schema}).scalar()
            if found is None:
                if not initialize:
                    raise ValueError("Initialize the team schema first using --team --init-admin.")
                # Identifier is strictly validated by workspace_name().
                db.exec_driver_sql('CREATE SCHEMA "' + schema + '"')
        return create_engine(base.url, pool_pre_ping=True, hide_parameters=True,
                             connect_args={"options": "-csearch_path=" + schema, "connect_timeout": 6})
    finally:
        base.dispose()


def personal_check(engine):
    # Also protect a provisioned database if someone points personal mode at
    # the team schema/file. The launcher normally keeps both stores separate.
    with engine.connect() as db:
        if db.execute(text("SELECT 1 FROM edge_identity_users LIMIT 1")).first():
            raise RuntimeError("This database contains team identities. Start Team Desk.")


def initialize_team(source, workspace, only):
    """Local terminal enrollment. No passwords in flags, environment, logs or public API."""
    from edgedesk.accounts.identity_store import IdentityStore, provisioned

    engine = workspace_engine(workspace, initialize=True)
    try:
        book = PaperStore(engine, source)
        book.start()
        if provisioned(engine, source):
            if only:
                raise ValueError("This team already has an administrator. Start with --team.")
            return
        users = IdentityStore(engine, source, secrets.token_bytes(48))
        users.start()
        print(f"First administrator for {workspace} / {source}. Use 12–128 characters for the password.")
        username = input("Administrator username (lowercase) > ").strip()
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("New password > ")
            if getpass("Confirm password > ") != password:
                raise ValueError("Passwords did not match.")
        users.bootstrap(username, password)
        print("Administrator ready. Sign in to register the other team members.")
    except (EOFError, GetPassWarning) as exc:
        raise ValueError("Use an interactive terminal that can hide passwords.") from exc
    finally:
        engine.dispose()
