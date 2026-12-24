"""Statement investigations. No command in this module changes a financial book."""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
import re

from sqlalchemy import MetaData, Table, select

from edgedesk.settlement.approval_store import _Journal
from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.settlement import posttrade
from edgedesk.market.research import IST
from edgedesk.settlement import statement_check, trade_report
from edgedesk.accounts.team_access import BOOK, CONTROL, SETTLE


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _balance(report):
    return {k:report[k] for k in ("as_of", "revision", "version")}


def _actions(row, actor):
    role, name, state = actor["role"], actor["username"], row["state"]
    if role not in SETTLE:
        return []
    if state == "resolved":
        return ["reopen"] if role in CONTROL else []
    allowed = ["note"]
    if state in ("open", "investigating"):
        if role in CONTROL or not row["owner"]:
            allowed.append("assign")
        if state == "investigating" and name == row["owner"]:
            allowed.append("submit")
    if state == "pending_review" and role in CONTROL and name not in (row["maker"], row["owner"]):
        allowed.append("review")
    return allowed


class CaseStore:
    def __init__(self, book, settlement, identity, approvals):
        self.engine, self.source = book.engine, book.source
        if any(obj.engine is not self.engine or obj.source != self.source
               for obj in (settlement, identity, approvals)):
            raise ValueError("Case stores must belong to the same book.")
        self.book, self.settlement = book, settlement
        self.identity, self.approvals = identity, approvals

    def start(self):
        with transaction(self.engine, False) as db:
            meta = MetaData()
            self.cases = Table("edge_recon_cases", meta, autoload_with=db)
            self.receipts = Table("edge_recon_receipts", meta, autoload_with=db)
            self.batches = Table("edge_trade_batches", meta, autoload_with=db)
            self.benefits = Table("edge_actions", meta, autoload_with=db, resolve_fks=False)

    def _snapshot(self, db):
        # Use the OMS lock and verified settlement history. A fill or adjustment
        # cannot slip between comparing the statement and recording a decision.
        paper = self.settlement._paper(db, self.book)
        _, history, _ = self.settlement._history(db)
        clock = self.book.clock().astimezone(IST)
        report = posttrade.report(paper, self.source, clock.date().isoformat(), history)
        return report, clock

    def _members(self, db):
        u = self.identity.users.c
        return list(db.scalars(select(u.username).where(u.account == self.source,
                    u.enabled.is_(True), u.role.in_(SETTLE)).order_by(u.username)))

    def _view(self, db, actor, report, clock, members, *, target=None):
        # Always include actionable work, even if many newer cases closed.
        c, r = self.cases.c, self.receipts.c
        recent = select(c.id).where(c.account == self.source, c.state == "resolved").order_by(
            c.updated.desc(), c.id.desc()).limit(100)
        visible = (c.state != "resolved") | c.id.in_(recent)
        if target is not None:
            visible |= c.id == target
        query = select(self.cases).where(c.account == self.source, visible)
        history = defaultdict(list)
        ids = query.with_only_columns(c.id)
        b = self.batches.c
        trades = {row.case_id: row for row in db.execute(select(b.case_id, b.id, b.trade_date)
                  .where(b.account == self.source, b.case_id.in_(ids)))}
        a = self.benefits.c
        benefits = dict(db.execute(select(a.case_id, a.reference).where(
            a.account == self.source, a.case_id.in_(ids))).all())
        events = select(r.case_id, r.event).where(r.account == self.source, r.version.is_not(None),
                                                   r.case_id.in_(ids)).order_by(r.case_id, r.version)
        for case_id, event in db.execute(events):
            history[case_id].append(event)
        items = []
        for row in db.execute(query.order_by((c.state == "resolved"), c.updated.desc(), c.id.desc())).mappings():
            finished = datetime.fromisoformat(row["resolved"]) if row["resolved"] else clock
            age = max(0, (finished - datetime.fromisoformat(row["created"])).total_seconds())
            high = any(d["delta_qty"] or abs(d["delta_paise"]) >= 50_000 or "symbol" in d.get("issues", ())
                       for d in row["differences"])
            pending = row["state"] == "pending_review"
            stale = pending and (row["owner"] not in members or not report["audit"]["ok"] or
                                 _balance(row["recheck"]) != _balance(report))
            public = {k:v for k,v in row.items() if k not in ("account","statement_digest","recheck")}
            if trade := trades.get(row["id"]):
                public.update(trade_batch_id=trade.id, trade_date=trade.trade_date)
            if row["id"] in benefits:
                public.update(benefit_reference=benefits[row["id"]])
            items.append(dict(public, actions=_actions(row, actor), severity="high" if high else "normal",
                              stale=stale, history=history[row["id"]], age_hours=round(age/3600, 1),
                              escalated=not row["resolved"] and age >= 86400))
        return dict(_balance(report), items=items, users=members, can_import=actor["role"] in SETTLE,
                    statement_template=report["statement_template"])

    def listing(self, principal):
        with transaction(self.engine, False) as db:
            actor = self.identity._require(db, principal, BOOK)
            report, clock = self._snapshot(db)
            return self._view(db, actor, report, clock, self._members(db))

    def _compare(self, report, body):
        if _balance(report) != _balance(body):
            raise Conflict("The paper or settlement book changed. Refresh and compare again.")
        # Shared rules compare settled cash, delivered units and total basis.
        # Whitespace, line order and equivalent decimal formats do not affect identity.
        _, result = posttrade.change(report, "statement", body)
        zero_basis = {p["symbol"] for p in report["positions"] if p["delivered_qty"] and not p["settled_cost"]}
        fingerprint = _digest(statement_check._parse(body["csv_text"], zero_basis))
        return result["differences"], fingerprint

    def _import(self, db, actor, report, now, body):
        differences, fingerprint = self._compare(report, body)
        c = self.cases.c
        prior = db.execute(select(c.id, c.state).where(c.account == self.source,
                c.as_of == report["as_of"], c.statement_digest == fingerprint)).first()
        if prior:
            return prior.id, None, dict(message="Existing statement case found. No duplicate was created.")
        if not differences:
            return None, None, dict(message="Statement matched the settled book. No case was opened.")
        result = db.execute(self.cases.insert().values(
            account=self.source, as_of=report["as_of"], statement_digest=fingerprint,
            opening_revision=report["revision"], opening_version=report["version"], differences=differences,
            maker=actor["username"], version=1, state="open", created=now, updated=now))
        return result.inserted_primary_key[0], 1, dict(state="open", action="import",
            note="Statement differed from the settled book.", message="Reconciliation case opened.")

    def open_trade(self, db, actor, batch, result, now):
        """Join the importer transaction. The receipt and batch link commit together."""
        fingerprint = _digest(["trade", batch["id"], batch["digest"]])
        inserted = db.execute(self.cases.insert().values(
            account=self.source, as_of=batch["trade_date"], statement_digest=fingerprint,
            opening_revision=batch["revision"], opening_version=batch["version"],
            differences=trade_report.breaks(result["lines"]), maker=actor["username"],
            version=1, state="open", created=now, updated=now))
        case_id = inserted.inserted_primary_key[0]
        event = dict(action="import", state="open", at=now, actor=actor["username"],
                     note=f"Execution discrepancies in trade batch #{batch['id']}.",
                     message="Trade reconciliation case opened.")
        db.execute(self.receipts.insert().values(account=self.source, actor_id=actor["id"],
            request_key=f"trade:{batch['id']}", fingerprint=fingerprint, case_id=case_id,
            version=1, event=event))
        return case_id

    def open_benefit(self, db, actor, item, report, now, cash, shares):
        ref, evidence = item["reference"], item["frozen"]
        amount, qty = evidence["cash_delta"], evidence["share_delta"]
        delta = dict(symbol=item["terms"]["symbol"], reason=f"Credit for {ref}",
                     account_qty=qty, statement_qty=shares, account_paise=amount,
                     statement_paise=cash, delta_qty=shares-qty, delta_paise=cash-amount)
        digest = _digest(["benefit", item["id"], ref, cash, shares])
        inserted = db.execute(self.cases.insert().values(
            account=self.source, as_of=report["as_of"], statement_digest=digest,
            opening_revision=report["revision"], opening_version=report["version"],
            differences=[delta], maker=actor["username"], version=1, state="open", created=now, updated=now))
        case_id = inserted.inserted_primary_key[0]
        event = dict(action="import", state="open", at=now, actor=actor["username"],
                     note=f"Reported benefit differs for {ref}.", message="Credit discrepancy opened.")
        db.execute(self.receipts.insert().values(account=self.source, actor_id=actor["id"],
            request_key=f"benefit:{item['id']}", fingerprint=digest, case_id=case_id,
            version=1, event=event))
        return case_id

    def _check_approval(self, db, row, report, proposal_id):
        # Resolve the reference against the verified approval log AND the applied
        # posting in this book. A proposal alone is never evidence of correction.
        item = _Journal(db, self.approvals.log, self.source).items.get(proposal_id)
        if not item or item["status"] != "APPROVED" or item["operation"] not in ("adjust","action","settle"):
            raise ValueError("Link a completed financial correction for this account.")
        receipt = item["receipt"]
        if receipt["version"] <= row["opening_version"] or receipt not in report["events"]:
            raise ValueError("The linked posting must follow the original discrepancy.")
        symbols = {d["symbol"] for d in row["differences"]}
        if item["operation"] == "adjust" and "CASH" not in symbols:
            raise ValueError("This case has no cash discrepancy.")
        if item["operation"] == "action" and receipt.get("symbol") not in symbols and "CASH" not in symbols:
            raise ValueError("That corporate action concerns a different instrument.")

    def _transition(self, db, actor, report, now, members, action, case_id, body):
        c = self.cases.c
        match = (c.account == self.source) & (c.id == case_id)
        row = db.execute(select(self.cases).where(match).with_for_update()).mappings().first()
        if not row:
            raise LookupError()
        if row["version"] != body["case_version"]:
            raise Conflict("Case changed. Refresh its history before deciding.")
        if action not in _actions(row, actor):
            raise PermissionError("This action requires the assigned investigator or an independent reviewer.")
        note = body["note"].strip()
        if not 5 <= len(note) <= 200 or not note.isprintable():
            raise ValueError("Provide a printable note of 5 to 200 characters.")
        change = dict(version=row["version"]+1, updated=now)
        event = dict(note=note, action=action)
        if action == "assign":
            owner = body["owner"]
            if actor["role"] not in CONTROL and owner != actor["username"]:
                raise PermissionError("Only administrators or risk officers may assign another member.")
            if owner not in members:
                raise ValueError("Choose an active investigator in this account.")
            change.update(owner=owner, state="investigating")
            event.update(owner=owner)
        elif action == "submit":
            b = self.batches.c
            batch = db.execute(select(b.trade_date, b.settings, b.settings_version, b.summary).where(
                b.account == self.source, b.case_id == case_id)).mappings().first()
            replacement_id = body.get("replacement_batch_id")
            a = self.benefits.c
            benefit = db.execute(select(self.benefits).where(
                a.account == self.source, a.case_id == case_id)).mappings().first()
            if benefit:
                if (body.get("approval_id") or replacement_id or
                        body["csv_text"].strip().upper() != benefit["reference"]):
                    raise ValueError("Confirm only the corporate action reference for this case.")
                frozen = benefit["frozen"]
                if (_balance(report) != _balance(body) or not report["audit"]["ok"]
                        or benefit["reported_cash"] != frozen["cash_delta"]
                        or benefit["reported_shares"] != frozen["share_delta"]):
                    raise Conflict("Refresh the book and reconcile the corrected credit in Corporate actions.")
                fingerprint = _digest([benefit["id"], benefit["version"], frozen])
                event.update(benefit_reference=benefit["reference"], credit_version=benefit["version"])
            elif batch:
                if _balance(report) != _balance(body):
                    raise Conflict("The book changed. Refresh and check the tradebook again.")
                replacement = None
                if replacement_id is not None:
                    replacement = db.execute(select(self.batches).where(
                        b.account == self.source, b.id == replacement_id)).mappings().first()
                    if not replacement:
                        raise ValueError("Choose a matching trade batch in this account.")
                    event.update(replacement_batch_id=replacement_id)
                event.update(settings_version=(replacement or batch)["settings_version"])
                fingerprint = _digest(trade_report.corrected_rows(report, batch, body, replacement))
            else:
                if replacement_id is not None:
                    raise ValueError("Only trade cases accept replacement batches.")
                differences, fingerprint = self._compare(report, body)
                if differences:
                    raise Conflict("The new statement still differs from the settled book. Investigate before submitting.")
            approval = body.get("approval_id")
            if approval is not None:
                self._check_approval(db, row, report, approval)
            evidence = dict(_balance(report), fingerprint=fingerprint)
            change.update(state="pending_review", recheck=evidence, approval_id=approval)
            event.update(_balance(report), approval_id=approval)
        elif action == "review":
            decision = body["decision"]
            if decision == "approve":
                if row["owner"] not in members or not report["audit"]["ok"] or _balance(row["recheck"]) != _balance(report):
                    raise Conflict("Evidence expired. Return the case for a fresh comparison.")
                change.update(state="resolved", resolved=now)
            elif decision == "return":
                change.update(state="investigating", recheck=None, approval_id=None)
            else:
                raise ValueError("Choose approve or return.")
            event.update(decision=decision)
        elif action == "reopen":
            change.update(state="investigating", resolved=None, recheck=None, approval_id=None)
        event.update(state=change.get("state", row["state"]), message="Case history updated.")
        changed = db.execute(self.cases.update().where(match, c.version == row["version"]).values(**change))
        if changed.rowcount != 1:
            raise Conflict("Case changed. Refresh its history before deciding.")
        return case_id, change["version"], event

    def command(self, principal, key, action, case_id, body):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise ValueError("Use a simple idempotency key up to 96 characters.")
        fingerprint = _digest([action, case_id, body])
        with self.identity._write() as db:
            # Serialize with role changes, then lock the paper book. Never take
            # a participant lock after acquiring the financial row.
            actor = self.identity._require(db, principal, SETTLE)
            members = self._members(db)
            report, clock = self._snapshot(db)
            now = clock.isoformat()
            r = self.receipts.c
            prior = db.execute(select(self.receipts).where(r.account == self.source,
                        r.actor_id == actor["id"], r.request_key == key)).mappings().first()
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise Conflict("This request key was already used with different instructions.")
                target, event = prior["case_id"], prior["event"]
            else:
                if action == "import":
                    target, version, event = self._import(db, actor, report, now, body)
                else:
                    target, version, event = self._transition(db, actor, report, now, members,
                                                              action, case_id, body)
                event.update(actor=actor["username"], at=now)
                db.execute(self.receipts.insert().values(account=self.source, actor_id=actor["id"],
                    request_key=key, fingerprint=fingerprint, case_id=target, version=version, event=event))
            view = self._view(db, actor, report, clock, members, target=target)
            current = next((item for item in view["items"] if item["id"] == target), None)
            return dict(view, item=current, message=event["message"], replayed=bool(prior))
