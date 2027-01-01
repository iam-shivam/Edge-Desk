"""Financial integrity and as-of reporting. Each read sees one locked producer boundary."""
from datetime import datetime
from time import time

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from edgedesk.operations import interlock
from edgedesk.settlement import accounting as model, accounting_journal as journal
from edgedesk.settlement import lifecycle, lifecycle_outbox as queue, lifecycle_store as stream
from edgedesk.settlement.accounting_schema import cuts, closes, registry, watch, history, heads, SCOPE
from edgedesk.settlement.lifecycle_schema import events
from edgedesk.settlement.lifecycle_worker import INVALID
from edgedesk.trading import fix_store
from edgedesk.trading.paper_store import Conflict, transaction


def saved_proof(scope, row, digest):
    return queue.checksum("close-v1", scope, row["day"], row["seq"], row["created"],
                          row["request_id"], row["report"], digest)


def catalog(scope, saved):
    if not saved:
        return None
    return queue.checksum("financial-closes-v1", scope, sorted((day,row["proof"]) for day,row in saved.items()))


def read_rows(db, table, scope, key):
    return db.execute(select(table).filter_by(**scope).order_by(key)).mappings().all()


def sources(db, scope, writing=False):
    # Match the publisher lock order. A worker only locking the lifecycle head can still finish.
    stmt = select(fix_store.sessions).filter_by(account=scope["account"], owner=scope["owner"])
    row = db.execute(stmt.with_for_update(read=not writing)).mappings().first()
    current = row["body"]["epoch"] if row else None
    selected = scope["epoch"] or current
    scope["epoch"] = selected
    h = queue.head(db, scope, lock=True) if selected else None
    if selected != current and not h:
        raise Conflict("Unknown paper session for this account.")
    return row if selected == current else None, h, current


def examine(db, scope, session, h):
    checks = {}
    report = dict(checks=checks, status="BLOCKED", entries=[], cuts=[], saved={})
    stage = "events"
    try:
        complete, _, _, valid = stream.inspect_stream(db, scope, h)
        checks["events"] = True
        checks["checkpoint"] = valid
        stage = "boundaries"
        rows = read_rows(db, events, scope, events.c.seq)
        boundaries = read_rows(db, cuts, scope, cuts.c.seq)
        journal.verify(scope, rows, boundaries)
        entries = model.facts(rows, boundaries)
        checks["boundaries"] = True
        stage = "ledger"
        book = fix_store.Book.load(db, (scope["account"], scope["owner"]), session) if session else None
        checks["ledger"] = model.ledger_ok(book.session.broker.state) if book else None
        stage = "delivery"
        checks["delivery"] = model.check_deliveries(entries) == complete["settled"]
        stage = "clearing"
        external = stream.reconcile(db, scope, complete, book)
        checks["clearing"] = external["Clearing"]
        checks["broker"] = external["FIX"]
        stage = "balances"
        asof = model.as_of(entries, max(e["day"] for e in entries), h["tail"])
        economic = lifecycle.risk_view(complete)
        checks["balances"] = (economic["positions"] == asof["positions"]
            and economic["outstanding"] == asof["outstanding"]
            and economic["settled"] == asof["settled"]
            and all(asof["totals"][k] == v for k,v in economic["risk"].items()))
        stage = "closes"
        saved = {}
        by_seq = {cut["seq"]:cut for cut in boundaries}
        for row in read_rows(db, closes, scope, closes.c.day):
            stamp = by_seq[row["seq"]]["digest"]
            lifecycle.require(row["proof"] == saved_proof(scope, row, stamp))
            lifecycle.require(row["report"] == model.as_of(entries, row["day"], row["seq"]))
            saved[row["day"]] = row
        lifecycle.require(db.scalar(select(registry.c.proof).filter_by(**scope)) == catalog(scope, saved))
        checks["closes"] = True
        report.update(entries=entries, cuts=boundaries, saved=saved)
        if False not in checks.values():
            report["status"] = "OK" if h["ack"] == h["tail"] else "PENDING"
    except INVALID:
        checks[stage] = False
    return report


def write_close(db, scope, report, day, cut, key):
    view = model.as_of(report["entries"], day, cut["seq"])
    item = dict(**scope, day=day, seq=cut["seq"], request_id=key,
                created=journal.utc(journal.clock()), report=view)
    item["proof"] = saved_proof(scope, item, cut["digest"])
    db.execute(closes.insert().values(**item))
    stmt = registry.update().filter_by(**scope) if report["saved"] else registry.insert().values(**scope)
    report["saved"][day] = item
    db.execute(stmt.values(proof=catalog(scope, report["saved"])))


def freeze(db, scope, report, day, expected, key):
    if report["status"] != "OK":
        raise Conflict("Wait for acknowledgement and resolve any failed checks before saving.")
    prior = next((row for row in report["saved"].values() if row["request_id"] == key), None)
    if prior:
        if prior["day"] != day or prior["seq"] != expected:
            raise Conflict("This request key belongs to another close.")
        return True
    if day in report["saved"]:
        raise Conflict("A close for this day already exists. It cannot be replaced.")
    if expected != report["cuts"][-1]["seq"]:
        raise Conflict("New facts arrived. Refresh before saving this close.")
    if day < min(e["day"] for e in report["entries"]) or day > max(
            datetime.now(model.IST).date().isoformat(), max(e["day"] for e in report["entries"])):
        raise Conflict("Choose a day within the paper book.")
    write_close(db, scope, report, day, report["cuts"][-1], key)
    return False


def automatic(db, scope, report, today):
    """Seal only completed IST days with activity and an observed boundary by that close."""
    if report["status"] != "OK":
        return
    days = {e["day"] for e in report["entries"]} | {model.ist_day(c["recorded"]) for c in report["cuts"]}
    for day in sorted(days - set(report["saved"])):
        if day >= today:
            continue
        end = model.close_time(day)
        cut = next((c for c in reversed(report["cuts"]) if c["recorded"] <= end), None)
        if cut:
            write_close(db, scope, report, day, cut, "auto:"+day)


def view(report, day, through, known):
    entries, saved, boundaries = report["entries"], report["saved"], report["cuts"]
    if day is None:
        day = max(e["day"] for e in entries)
    frozen = saved.get(day)
    index = {c["seq"]:c for c in boundaries}
    default_selection = known is None and through is None
    if known is not None:
        through = max((c["seq"] for c in boundaries if c["recorded"] <= known), default=0)
    if through is None:
        if frozen:
            through = frozen["seq"]
        else:
            through = max((c["seq"] for c in boundaries if c["recorded"] <= model.close_time(day)), default=0)
    if through not in index and through != 0:
        raise Conflict("Select a complete transaction boundary for this paper session.")
    if boundaries[0]["legacy"] and not through:
        if not default_selection:
            raise Conflict("No verified knowledge history before the upgrade baseline.")
        through = boundaries[0]["seq"]
    comparison = model.compare(entries, day, through)
    if frozen and through == frozen["seq"]:
        comparison["original"] = frozen["report"]
    return dict(day=day, through=through, **comparison,
                cuts=[dict(seq=c["seq"], recorded=c["recorded"], legacy=c["legacy"]) for c in boundaries],
                closes=[dict(day=r["day"], through=r["seq"], created=r["created"],
                             automatic=r["request_id"].startswith("auto:"), proof=r["proof"])
                        for r in sorted(saved.values(), key=lambda r:r["day"], reverse=True)])


def run(engine, account, owner, epoch=None, day=None, through=None, known=None, expected=None, key=None):
    if account != "demo":
        raise Conflict("Only the paper simulator has a financial history.")
    write = expected is not None
    scope = dict(account=account, owner=owner, epoch=epoch)
    with transaction(engine, write) as db:
        if write:
            interlock.require_open(db, account)
        session, h, current = sources(db, scope, write)
        archived = db.scalars(select(heads.c.epoch).filter_by(account=account, owner=owner)
                              .where(heads.c.epoch != current, heads.c.tail > 0)
                              .order_by(heads.c.updated.desc())).all()
        response = dict(mode="paper", epoch=scope["epoch"], archived=scope["epoch"] != current,
                        archives=list(archived), tail=h["tail"] if h else 0, replayed=False,
                        status="EMPTY", history=[], checks={}, last_scan=None)
        if not h or not h["tail"]:
            if write:
                raise Conflict("Create a paper trade before saving a closing report.")
            return response
        report = examine(db, scope, session, h)
        if write:
            response["replayed"] = freeze(db, scope, report, day, expected, key)
            through = None
        response.update(status=report["status"], checks=report["checks"])
        if report["status"] != "BLOCKED":
            response.update(view(report, day, through, known))
        response["last_scan"] = db.scalar(select(watch.c.checked).filter_by(**scope))
        logs = select(history).filter_by(**scope).order_by(history.c.revision.desc()).limit(20)
        response["history"] = [{k:r[k] for k in ("status","checked","failed","seq")} for r in
                               db.execute(logs).mappings()]
        return response


class Monitor:
    """A bounded sweep in the paper lifecycle worker. Never posts to a trading book."""

    def __init__(self, engine, account, clock=time):
        self.engine, self.account, self.clock = engine, account, clock
        self.counts = dict(scans=0, blocked=0, closes=0, errors=0)

    def metrics(self):
        return "".join(f"# TYPE edge_finance_{k}_total counter\nedge_finance_{k}_total {v}\n"
                       for k,v in self.counts.items())

    def revision(self, db, owner):
        scope = dict(account=self.account, owner=owner)
        changes = db.scalar(select(func.sum(watch.c.revision)).select_from(watch).filter_by(**scope))
        saved = db.scalar(select(func.count()).select_from(closes).filter_by(**scope))
        return int(changes or 0) + int(saved)

    def poll(self):
        if self.account != "demo":
            return
        join = heads.outerjoin(watch, and_(*(heads.c[k] == watch.c[k] for k in SCOPE)))
        stmt = select(*(heads.c[k] for k in SCOPE)).select_from(join).where(
            heads.c.account == self.account, heads.c.tail > 0,
            or_(watch.c.version.is_(None), watch.c.version != heads.c.version,
                watch.c.due <= int(self.clock()))).order_by(func.coalesce(watch.c.due, 0), heads.c.updated).limit(8)
        with transaction(self.engine, False) as db:
            scopes = db.execute(stmt).mappings().all()
        for scope in scopes:
            try:
                self.check(dict(scope))
            except Conflict:
                return  # Recovery interlock.
            except (SQLAlchemyError, *INVALID):
                self.counts["errors"] += 1

    def check(self, scope):
        if self.account != "demo" or scope["account"] != self.account:
            raise Conflict("A demo account is required.")
        with transaction(self.engine, True) as db:
            interlock.require_open(db, self.account)
            session, h, _ = sources(db, scope, True)
            if not h or not h["tail"]:
                return
            report = examine(db, scope, session, h)
            checks, status = report["checks"], report["status"]
            initial = len(report["saved"])
            now = journal.clock()
            automatic(db, scope, report, now.astimezone(model.IST).date().isoformat())
            prev = db.execute(select(watch).filter_by(**scope)).mappings().first()
            revision = prev["revision"] if prev else 0
            checked = journal.utc(now)
            if not prev or (prev["checks"], prev["status"]) != (checks, status):
                revision += 1
                failed = [k for k,v in checks.items() if v is False]
                db.execute(history.insert().values(**scope, revision=revision, checked=checked,
                                                   status=status, seq=h["tail"], failed=failed))
            statement = watch.update().filter_by(**scope) if prev else watch.insert().values(**scope)
            db.execute(statement.values(checked=checked, due=int(self.clock())+60, checks=checks,
                                        status=status, revision=revision, version=h["version"]))
        self.counts["scans"] += 1
        self.counts["blocked"] += int(status == "BLOCKED")
        self.counts["closes"] += len(report["saved"])-initial
