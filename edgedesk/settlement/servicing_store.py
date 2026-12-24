"""Account-scoped corporate action decisions and paper settlement instructions."""
from collections import defaultdict
import re

from sqlalchemy import MetaData, Table, select

from edgedesk.accounts.team_access import BOOK, CONTROL, SETTLE
from edgedesk.market.research import IST, SYMS
from edgedesk.settlement import entitlements, posttrade
from edgedesk.settlement.case_store import _digest
from edgedesk.trading.paper_store import Conflict, transaction


WORKER = dict(id=-1, username="scheduler", role="worker")
MUTABLE = ("scheduled", "review", "ineligible", "frozen")


def _ready(terms, clock):
    today = clock.date().isoformat()
    return terms["record_date"] < today or (terms["record_date"] == today and clock.hour >= 16)


def _active_key(terms):
    return "|".join(terms[k] for k in ("symbol", "kind", "record_date"))


def _due(row, report):
    return (row["terms"]["payment_date"] <= report["today"] == report["as_of"]
            and report["working_day"])


def _public(row):
    snapshot = row["frozen"] or {}
    data = {k:row[k] for k in ("id", "status", "version", "maker", "checker", "reason",
                                 "settlement_version", "reported_cash", "reported_shares", "case_id")}
    for name in ("held", "cash_delta", "share_delta", "fraction_numerator", "fraction_denominator"):
        data[name] = snapshot.get(name, 0)
    return dict(data, **row["terms"])


class ServicingStore:
    def __init__(self, book, settlement, identity=None, cases=None):
        self.engine, self.source = book.engine, book.source
        for store in (settlement, identity, cases):
            if store and (store.engine is not self.engine or store.source != self.source):
                raise ValueError("All servicing components must belong to the same book.")
        self.book, self.settlement = book, settlement
        self.identity, self.cases = identity, cases

    def start(self):
        meta = MetaData()
        with transaction(self.engine, False) as db:
            self.actions, self.history, self.requests, self.nav = [
                Table("edge_" + name, meta, autoload_with=db, resolve_fks=False)
                for name in ("actions", "action_history", "servicing_receipts", "nav_snapshots")]

    def _write(self):
        return self.identity._write() if self.identity else transaction(self.engine)

    def _actor(self, db, principal, roles):
        if self.identity:
            return self.identity._require(db, principal, roles)
        return dict(id=0, username="personal", role="admin")

    def _now(self):
        return self.book.clock().astimezone(IST)

    def _snapshot(self, db):
        # All changes share the OMS row lock, including snapshots and the poller.
        paper = self.settlement._paper(db, self.book)
        _, events, _ = self.settlement._history(db)
        clock = self._now()
        report = posttrade.report(paper, self.source, clock.date().isoformat(), events)
        quotes = paper["view"]["quotes"]
        if self.book.scanner:
            from edgedesk.trading.paper_store import fresh
            marks = self.book._row(db, False)["snapshot"].get("marks", {})
            for symbol, quote in quotes.items():
                stamp = marks.get(symbol)
                quote.update(at=stamp, fresh=bool(stamp and fresh(stamp, clock.isoformat())))
        return report, quotes, clock

    def _rows(self, db):
        a = self.actions.c
        return db.execute(select(self.actions).where(a.account == self.source).order_by(a.id.desc())).mappings().all()

    def _prior(self, db, actor, key, fingerprint):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise ValueError("Invalid idempotency key.")
        r = self.requests.c
        prior = db.execute(select(self.requests).where(r.account == self.source,
            r.actor_id == actor["id"], r.request_key == key)).mappings().first()
        if prior and prior["fingerprint"] != fingerprint:
            raise Conflict("Request key already used with different instructions.")
        return prior

    def _receipt(self, db, actor, key, fingerprint, message, snapshot_id=None):
        db.execute(self.requests.insert().values(account=self.source, actor_id=actor["id"],
            request_key=key, fingerprint=fingerprint, message=message, snapshot_id=snapshot_id))

    def _allowed(self, row, actor, report, clock, case_state):
        if actor["role"] not in SETTLE:
            return []
        manage = actor["role"] in CONTROL
        independent = not self.identity or actor["id"] != row["maker_id"]
        status = row["status"]
        allowed = []
        if status in MUTABLE:
            if manage or actor["id"] == row["maker_id"]:
                allowed.append("amend")
            if manage:
                allowed.append("cancel")
            if status != "frozen" and _ready(row["terms"], clock):
                allowed.append("freeze")
        if status == "frozen" and manage and independent:
            allowed.extend(["approve", "return"])
        if status == "approved" and manage:
            allowed.append("return")
            if _due(row, report):
                allowed.append("process")
        if status == "paid" and case_state not in ("resolved", "pending_review"):
            allowed.append("reconcile")
        return allowed

    def _case_states(self, db):
        if not self.cases:
            return {}
        c = self.cases.cases.c
        a = self.actions.c
        linked = select(a.case_id).where(a.account == self.source, a.case_id.is_not(None))
        return dict(db.execute(select(c.id, c.state).where(c.account == self.source, c.id.in_(linked))).all())

    def _view(self, db, actor, report, clock):
        history = defaultdict(list)
        h = self.history.c
        for item_id, event in db.execute(select(h.action_id, h.event).where(
                h.account == self.source).order_by(h.action_id, h.version)):
            history[item_id].append(event)
        states = self._case_states(db)
        items = []
        for row in self._rows(db):
            state = states.get(row["case_id"])
            items.append(dict(_public(row), history=history[row["id"]], case_state=state,
                              actions=self._allowed(row, actor, report, clock, state)))
        return dict(team=bool(self.identity), today=report["today"], symbols=sorted(SYMS),
                    can_import=actor["role"] in SETTLE, can_manage=actor["role"] in CONTROL, items=items)

    def listing(self, principal):
        with transaction(self.engine, False) as db:
            actor = self._actor(db, principal, BOOK)
            report, _, clock = self._snapshot(db)
            return self._view(db, actor, report, clock)

    def _record(self, db, row, changes, actor, now, action, note):
        version = row["version"]+1 if row else 1
        if row:
            a = self.actions.c
            item_id = row["id"]
            written = db.execute(self.actions.update().where(a.account == self.source,
                a.id == item_id, a.version == row["version"]).values(**changes, version=version))
            if written.rowcount != 1:
                raise Conflict("The announcement changed. Refresh and retry.")
        else:
            result = db.execute(self.actions.insert().values(account=self.source, version=version, **changes))
            item_id = result.inserted_primary_key[0]
        event = dict(action=action, actor=actor["username"], at=now.isoformat(), note=note,
                     version=version, **{k:v for k,v in changes.items() if k not in (
                         "active_key", "maker_id", "checker_id")})
        db.execute(self.history.insert().values(account=self.source, action_id=item_id, version=version,
                                                 event=event))

    def _eligibility(self, report, terms, clock):
        if not _ready(terms, clock):
            return dict(status="scheduled", reason="Waiting for the record date at 16:00 IST.", frozen=None)
        evidence = entitlements.evaluate(report, terms)
        status = "frozen" if evidence["status"] == "eligible" else evidence["status"]
        return dict(status=status, reason=evidence["reason"], frozen=dict(
            evidence, revision=report["revision"], version=report["version"], at=clock.isoformat()))

    def _register(self, db, terms, actor, report, clock, row=None, note="Announcement recorded."):
        if any(e["kind"] == terms["kind"] and e.get("symbol") == terms["symbol"]
               and not e.get("reference") and e["as_of"] in (terms["record_date"], terms["payment_date"])
               for e in report["events"]):
            raise Conflict("Check the existing manual benefit for this symbol and date.")
        key = _active_key(terms)
        a = self.actions.c
        other = db.scalar(select(a.id).where(a.account == self.source, a.active_key == key))
        if other and (not row or row["id"] != other):
            raise Conflict("Another announcement uses this symbol, action and record date.")
        if row and terms["reference"] != row["reference"]:
            raise ValueError("Keep the original reference when amending terms.")
        changes = dict(self._eligibility(report, terms, clock), terms=terms,
                       reference=terms["reference"], active_key=key, maker=actor["username"],
                       maker_id=actor["id"], checker_id=None, checker=None)
        self._record(db, row, changes, actor, clock, "amend" if row else "import", note)

    def _current_role(self, db, uid, roles):
        if not self.identity:
            return uid == 0
        # The identity realm is locked before the paper row. Avoid inverting
        # the participant/OMS lock order used by financial approvals.
        user = self.identity._user(db, uid)
        return bool(user and user.enabled and user.role in roles)

    def _payment(self, db, row, report):
        if not _due(row, report):
            raise Conflict("Payment is not due on this working day.")
        if (not self._current_role(db, row["maker_id"], SETTLE)
                or not self._current_role(db, row["checker_id"], CONTROL)
                or (self.identity and row["maker_id"] == row["checker_id"])):
            raise Conflict("Authorization changed. Return this action for review.")
        terms = row["terms"]
        data = dict(terms=terms, frozen=row["frozen"], as_of=report["today"],
                    revision=report["revision"], version=report["version"])
        result = self.settlement.submit_in(db, self.book, "entitlement:"+str(row["id"]),
                                           "entitlement", data)
        return dict(status="paid", settlement_version=result["receipt"]["version"],
                    reason="Benefit posted to the paper settlement book.")

    def _reconcile(self, db, row, actor, report, clock, body):
        cash, shares = body["reported_cash"], body["reported_shares"]
        frozen = row["frozen"]
        matches = (cash, shares) == (frozen["cash_delta"], frozen["share_delta"])
        changes = dict(reported_cash=cash, reported_shares=shares, status="paid",
                       reason="Reported credit matches." if matches else "Reported credit differs.")
        if not matches and self.identity and not row["case_id"]:
            changes["case_id"] = self.cases.open_benefit(
                db, actor, row, report, clock.isoformat(), cash, shares)
        return changes

    def _apply(self, db, row, actor, report, clock, action, body):
        note = body["note"].strip()
        if len(note) < 5 or len(note) > 200 or not note.isprintable():
            raise ValueError("Use a printable note of 5 to 200 characters.")
        if action == "amend":
            terms = entitlements.parse(body["csv_text"])
            if len(terms) != 1:
                raise ValueError("Amend exactly one announcement.")
            self._register(db, terms[0], actor, report, clock, row, note)
            return
        if action == "freeze":
            change = self._eligibility(report, row["terms"], clock)
        elif action == "cancel":
            change = dict(status="cancelled", active_key=None, reason=note)
        elif action == "return":
            change = dict(status="review", checker_id=None, checker=None, reason=note)
        elif action == "approve":
            if not self._current_role(db, row["maker_id"], SETTLE):
                raise Conflict("The maker no longer has access. Amend and resubmit.")
            evidence = entitlements.evaluate(report, row["terms"], frozen=row["frozen"])
            if evidence["status"] != "eligible":
                raise Conflict(evidence["reason"])
            change = dict(status="approved", checker_id=actor["id"], checker=actor["username"],
                          reason="Approved for scheduled paper payment.")
        elif action == "process":
            change = self._payment(db, row, report)
        elif action == "reconcile":
            change = self._reconcile(db, row, actor, report, clock, body)
        else:
            raise ValueError("Unknown corporate action instruction.")
        self._record(db, row, change, actor, clock, action, note)

    def command(self, principal, key, action, item_id, body):
        roles = CONTROL if action in ("approve", "return", "cancel", "process") else SETTLE
        batch = entitlements.parse(body["csv_text"]) if action == "import" else None
        digest = _digest(["actions", action, item_id, batch or body])
        with self._write() as db:
            actor = self._actor(db, principal, roles)
            report, _, clock = self._snapshot(db)
            prior = self._prior(db, actor, key, digest)
            if prior:
                message = prior["message"]
            elif batch:
                existing = {r["reference"]:r for r in self._rows(db)}
                imported = 0
                for terms in batch:
                    old = existing.get(terms["reference"])
                    if old:
                        if old["terms"] != terms:
                            raise Conflict("This reference exists. Amend it instead of overwriting history.")
                        continue
                    self._register(db, terms, actor, report, clock)
                    imported += 1
                noun = "announcement" if imported == 1 else "announcements"
                message = f"Imported {imported} {noun}."
                if imported != len(batch):
                    message += f" Skipped {len(batch)-imported} already on file."
            else:
                row = next((r for r in self._rows(db) if r["id"] == item_id), None)
                if not row:
                    raise LookupError("Announcement unavailable.")
                if body["version"] != row["version"]:
                    raise Conflict("The announcement changed. Refresh before deciding.")
                state = self._case_states(db).get(row["case_id"])
                if action not in self._allowed(row, actor, report, clock, state):
                    raise PermissionError("Action unavailable for this role, decision or date.")
                self._apply(db, row, actor, report, clock, action, body)
                message = "Corporate action updated."
            if not prior:
                self._receipt(db, actor, key, digest, message)
            return dict(self._view(db, actor, report, clock), replayed=bool(prior), message=message)

    def pending(self):
        a = self.actions.c
        with transaction(self.engine, False) as db:
            return list(db.scalars(select(a.id).where(a.account == self.source,
                a.status.in_(("scheduled", "approved"))).order_by(a.id)))

    def run_due(self):
        """Retry on restart. A benefit, outbox event and decision share one commit."""
        count = 0
        # Filter future actions before replaying any ledger or taking a write
        # lock. Recheck the status, date and permissions in each transaction.
        a = self.actions.c
        now = self._now()
        with transaction(self.engine, False) as db:
            candidates = db.execute(select(a.id, a.terms, a.status).where(a.account == self.source,
                a.status.in_(("scheduled", "approved"))).order_by(a.id)).all()
        for item_id, terms, status in candidates:
            if status == "scheduled" and not _ready(terms, now):
                continue
            if status == "approved" and terms["payment_date"] > now.date().isoformat():
                continue
            with self._write() as db:
                report, _, clock = self._snapshot(db)
                row = db.execute(select(self.actions).where(
                    a.account == self.source, a.id == item_id)).mappings().one()
                if row["status"] == "scheduled" and _ready(row["terms"], clock):
                    self._apply(db, row, WORKER, report, clock, "freeze", dict(note="Record-date check."))
                elif row["status"] == "approved" and _due(row, report):
                    try:
                        with db.begin_nested():
                            self._apply(db, row, WORKER, report, clock, "process", dict(note="Due paper benefit."))
                    except (Conflict, ValueError) as exc:
                        self._record(db, row, dict(status="review", checker=None, checker_id=None,
                            reason=str(exc)[:250]), WORKER, clock, "return", "Scheduled check requires review.")
                else:
                    continue
                count += 1
        return count
