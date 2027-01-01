"""Two-person controls for one local team paper account.

Lock users in ascending ID order, then the paper account, for every mutation.
The approval event and its exact financial effect commit or roll back together.
Stored commands are immutable. Digests detect accidental history changes, not
rewrites by a privileged administrator with control of the entire database.
"""
from hashlib import sha256
import json
import re

from sqlalchemy import MetaData, Table, select

from edgedesk.operations import financial_events
from edgedesk.trading.paper_store import Conflict, transaction
from edgedesk.market.research import IST


class Denied(PermissionError):
    pass


class Missing(LookupError):
    pass


CHECKERS = {"admin", "risk"}
OPERATIONS = {"limits", "action", "calendar", "adjust", "settle", "margin"}
TERMINAL = {"approve":"APPROVED", "reject":"REJECTED", "cancel":"CANCELLED"}


def _digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode("utf8")).hexdigest()


def _maker(user, operation):
    if operation == "margin":
        if user["role"] not in ("trader", "admin"):
            raise Denied("Only traders and administrators own margin books.")
        return
    if operation not in OPERATIONS:
        raise ValueError("Unknown approval operation.")
    if user["role"] not in CHECKERS and not (user["role"] == "trader" and operation == "settle"):
        raise Denied("This role cannot propose that operation.")


def _actor(identity, db, uid):
    actor = identity.actor(db, uid)
    if not actor or actor["id"] != uid:
        raise Denied("An active account is required for each participant.")
    return actor


def _seal(previous, row):
    return _digest([previous, row["account"], row["sequence"], row["proposal"], row["phase"],
                    row["actor_id"], row["request_key"], row["fingerprint"], row["event"]])


class _Journal:
    """Rebuild pending requests, decisions and original receipts in sequence."""
    def __init__(self, db, table, account):
        self.table, self.account = table, account
        self.items, self.receipts = {}, {}
        self.next, self.previous = 1, ""
        rows = select(table).where(table.c.account == account).order_by(table.c.sequence)
        for row in db.execute(rows).mappings():
            if row["sequence"] != self.next or row["digest"] != _seal(self.previous, row):
                raise Conflict("Approval history integrity check failed. Review a trusted backup.")
            self._apply(row)

    def _apply(self, row):
        p, event = row["proposal"], row["event"]
        if row["phase"] == "PROPOSAL":
            item = dict(event, status="PENDING", checker_id=None, checker=None, checker_role=None,
                        decided=None, note="", receipt=None, digest=row["digest"], decision_digest=None)
        else:
            # Reinsert after the decision so a recently closed old request
            # appears in the most recent hundred decisions.
            prior = self.items.pop(p, None)
            if not prior or prior["digest"] != event["proposal_digest"] or prior["status"] != "PENDING":
                raise Conflict("Approval decision does not match a pending request.")
            item = dict(prior, **event, decision_digest=row["digest"])
        self.items[p] = item
        self.receipts[(row["actor_id"], row["request_key"])] = (row["fingerprint"], item)
        self.previous = row["digest"]
        self.next += 1
        return item

    def replay(self, uid, key, fingerprint):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise ValueError("Use a simple idempotency key up to 96 characters.")
        existing = self.receipts.get((uid,key))
        if existing:
            if existing[0] != fingerprint:
                raise Conflict("This request key was used for different instructions.")
            return dict(item=existing[1], replayed=True)
        return None

    def append(self, db, phase, p, actor_id, key, fingerprint, event):
        row = dict(account=self.account, sequence=self.next, proposal=p, phase=phase,
                   actor_id=actor_id, request_key=key, fingerprint=fingerprint, event=event)
        row["digest"] = _seal(self.previous, row)
        db.execute(self.table.insert().values(**row))
        item = self._apply(row)
        financial_events.approval(db, row, item['operation'])
        return dict(item=item, replayed=False)


class ApprovalStore:
    def __init__(self, engine, source):
        self.engine, self.source = engine, source

    def start(self):
        with transaction(self.engine, False) as db:
            self.log = Table("edge_approval_events", MetaData(), autoload_with=db)

    def _scope(self, book, settlement, identity):
        if any(obj.engine is not self.engine or obj.source != self.source
               for obj in (book, settlement, identity)):
            raise Denied("Approval stores must share the current account.")

    def listing(self, book, settlement, identity, user_id):
        self._scope(book, settlement, identity)
        with transaction(self.engine, False) as db:
            actor = _actor(identity, db, user_id)
            if actor["role"] not in {"admin", "risk", "trader", "auditor"}:
                raise Denied("This role cannot inspect financial approval requests.")
            row = book._row(db, True)
            journal = _Journal(db, self.log, self.source)
            _, events, _ = settlement._history(db)
            recent = []
            for item in reversed(journal.items.values()):
                if item["operation"] == "margin":
                    if actor["role"] == "trader" and item["maker_id"] != user_id:
                        continue
                    if item["status"] == "PENDING":
                        from edgedesk.risk.margin_schema import books
                        current = db.scalar(select(books.c.revision).filter_by(
                            account=self.source, owner=str(item["maker_id"]))) or 0
                        item = dict(item, margin_stale=current != item["revision"])
                recent.append(item)
            # Do not hide an actionable request behind a page of completed work.
            pending = [r for r in recent if r["status"] == "PENDING"]
            closed = [r for r in recent if r["status"] != "PENDING"]
            return dict(items=pending+closed[:100], revision=row["revision"], version=len(events))

    @staticmethod
    def _execute(db, book, settlement, row, proposal_id, data, *, preview):
        """A real domain validation with no writes, or the identical operation under lock."""
        op, payload = data["operation"], data["payload"]
        if op == "margin":
            from edgedesk.risk.margin_store import approve_in
            if book.scanner or payload.get("expected") != data["revision"]:
                raise Denied("A reviewed demo margin account is required.")
            return approve_in(db, book.source, data["maker_id"], proposal_id, payload, preview=preview)
        if row["revision"] != data["revision"]:
            raise Conflict("Paper account revision changed. Review and submit a new proposal.")
        key = f"approval:{proposal_id}"  # API keys never contain a colon.
        if op == "limits":
            if set(payload) != {"max_order","max_symbol","max_gross","daily_loss"}:
                raise ValueError("Include the four reviewed paper risk limits.")
            result = book.submit_in(db, key, dict(action="limits", **payload), preview=preview)
            if not result["accepted"]:
                raise ValueError(result["receipt"]["message"])
            receipt = dict(result["receipt"], revision=result["revision"])
            before = row["snapshot"]
            open_ids = {o["id"] for o in before["orders"] if o["status"] in ("OPEN", "PARTIAL")}
            cancelled = [o["id"] for o in result["account"]["orders"]
                         if o["id"] in open_ids and o["status"] == "CANCELLED"]
            effect = dict(previous=before["limits"], limits=payload, cancelled=cancelled,
                          snapshot=result["account"]["summary"])
        else:
            if payload["revision"] != data["revision"] or payload["version"] != data["version"]:
                raise Conflict("The proposal and its reviewed balances differ.")
            result = settlement.submit_in(db, book, key, op, payload, preview=preview)
            receipt = result["receipt"]
            # The actual posting timestamp will differ from the review time.
            effect = {k:v for k,v in receipt.items() if k != "at"}
        if result["replayed"]:
            raise Conflict("An execution already exists for this proposal. Review the approval journal.")
        return effect, receipt

    def propose(self, book, settlement, identity, user_id, key, command):
        self._scope(book, settlement, identity)
        fingerprint = _digest(["propose", command])
        with transaction(self.engine) as db:
            maker = _actor(identity, db, user_id)
            _maker(maker, command["operation"])
            row = book._row(db, True)
            journal = _Journal(db, self.log, self.source)
            prior = journal.replay(user_id, key, fingerprint)
            if prior:
                return prior
            p = journal.next
            effect, _ = self._execute(db, book, settlement, row, p,
                                      dict(command, maker_id=user_id), preview=True)
            event = dict(command, id=p, maker_id=user_id, maker=maker["username"], maker_role=maker["role"],
                         created=book.clock().astimezone(IST).isoformat(), preview=effect)
            return journal.append(db, "PROPOSAL", p, user_id, key, fingerprint, event)

    def decide(self, book, settlement, identity, user_id, key, proposal_id, decision, note=""):
        self._scope(book, settlement, identity)
        if decision not in TERMINAL:
            raise ValueError("Unknown approval decision.")
        note = note.strip()
        if len(note) > 240 or (note and not note.isprintable()) or (not note and decision == "reject"):
            raise ValueError("Use a printable note up to 240 characters. Rejections need a reason.")
        fingerprint = _digest([decision, proposal_id, note])
        with transaction(self.engine) as db:
            t = self.log.c
            # Read only the immutable proposer ID before acquiring participant locks.
            maker_id = db.scalar(select(t.actor_id).where(t.account == self.source,
                                  t.sequence == proposal_id, t.phase == "PROPOSAL"))
            if maker_id is None:
                raise Missing("Approval request unavailable for this account.")
            # A disabled maker blocks execution. An active independent reviewer
            # must still be able to reject the pending request without posting it.
            participants = {maker_id, user_id} if decision == "approve" else {user_id}
            actors = {uid:_actor(identity, db, uid) for uid in sorted(participants)}
            checker = actors[user_id]
            if decision == "cancel":
                if maker_id != user_id:
                    raise Denied("Only the maker can cancel a proposal.")
            elif maker_id == user_id or checker["role"] not in CHECKERS:
                raise Denied("A different administrator or risk officer must review this proposal.")
            row = book._row(db, True)
            journal = _Journal(db, self.log, self.source)
            item = journal.items.get(proposal_id)
            if not item or item["maker_id"] != maker_id:
                raise Conflict("The original maker could not be verified.")
            prior = journal.replay(user_id, key, fingerprint)
            if prior:
                return prior
            if item["status"] != "PENDING":
                raise Conflict("This request has already been decided.")
            if decision == "cancel":
                _maker(checker, item["operation"])
            receipt = None
            if decision == "approve":
                _maker(actors[maker_id], item["operation"])
                effect, receipt = self._execute(db, book, settlement, row, proposal_id, item, preview=False)
                if effect != item["preview"]:
                    raise Conflict("The financial effect changed. Review and submit a new proposal.")
            event = dict(status=TERMINAL[decision], checker_id=user_id, checker=checker["username"],
                         checker_role=checker["role"], decided=book.clock().astimezone(IST).isoformat(),
                         note=note, receipt=receipt, proposal_digest=item["digest"])
            return journal.append(db, "DECISION", proposal_id, user_id, key, fingerprint, event)
