"""Compare a restored paper account with a separately retained, authenticated receipt."""
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import json
from secrets import token_hex

from sqlalchemy import select

from edgedesk.market.research import IST
from edgedesk.operations.interlock import CONTROL, DECISIONS
from edgedesk.operations.outbox import _digest, _metadata
from edgedesk.settlement import posttrade
from edgedesk.trading.paper_store import Conflict, transaction

FIELDS = ("revision", "decisions", "cash", "positions", "postings", "settlement", "events")


def _encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def _digest_rows(rows):
    digest = sha256()
    for item in rows:
        digest.update(_encode(item) + b"\n")
    return digest.hexdigest()


def _seal(secret, data):
    return hmac.digest(bytes.fromhex(secret), _encode(data), "sha256").hex()


def _verify(secret, receipt):
    if not isinstance(receipt, dict) or set(receipt) != {"evidence", "seal"}:
        raise ValueError("Choose a recovery receipt exported from this book.")
    data, signature = receipt["evidence"], receipt["seal"]
    if (not isinstance(data, dict) or data.get("format") != "edge-control-1"
            or not isinstance(signature, str) or not signature.isascii()
            or not hmac.compare_digest(_seal(secret, data), signature)):
        raise ValueError("Receipt changed or belongs to another book.")
    return data


def _time():
    return datetime.now(timezone.utc).isoformat()


class RecoveryControl:
    """The account and interlock row are always locked in that order."""

    def __init__(self, book, settlement, queue, *, team):
        self.book, self.settlement, self.queue = book, settlement, queue
        self.source, self.team = book.source, team

    def _lock(self, db):
        self.book._row(db, True)
        return db.execute(select(CONTROL).where(
            CONTROL.c.account == self.source).with_for_update()).mappings().one()

    def _events(self, db):
        events, audit = self.queue.events, self.queue.audit
        joined = events.outerjoin(audit, (events.c.account == audit.c.account)
                                  & (events.c.event_id == audit.c.event_id))
        query = select(events, audit.c.fingerprint.label("recorded"), audit.c.book, audit.c.cash_delta,
                       audit.c.sequence.label("audit_sequence")).select_from(joined).where(
                           events.c.account == self.source).order_by(events.c.sequence)
        for row in db.execute(query).mappings():
            if _digest(row) != row["fingerprint"]:
                raise ValueError("Damaged event.")
            book, delta = _metadata(row["payload"])
            if row["recorded"] is not None:
                if (row["recorded"] != row["fingerprint"] or row["audit_sequence"] != row["sequence"]
                        or (row["book"], row["cash_delta"]) != (book, delta)):
                    raise ValueError("Damaged audit index.")
            elif row["status"] == "delivered":
                raise ValueError("Delivery missing from index.")
            if book in ("paper", "settlement"):
                yield row["fingerprint"]

    def _facts(self, db):
        # Replay decisions, postings and settlement inside the same transaction.
        paper = self.settlement._paper(db, self.book)
        digest, history, _ = self.settlement._history(db)
        today = self.book.clock().astimezone(IST).date().isoformat()
        audit = posttrade.report(paper, self.source, today, history)["audit"]
        if not audit["ok"]:
            raise ValueError("Financial replay failed.")
        events = self.book.events
        rows = db.execute(select(events).where(events.c.account == self.source)
                          .order_by(events.c.revision)).mappings()
        view = paper["view"]
        return dict(revision=paper["revision"], decisions=_digest_rows(dict(r) for r in rows),
                    cash=view["summary"]["cash"], positions=_digest_rows(view["positions"]),
                    postings=_digest_rows(view["journal"]), settlement=digest,
                    settlement_version=len(history), events=_digest_rows(self._events(db)))

    def checkpoint(self):
        with transaction(self.book.engine) as db:
            row = self._lock(db)
            if row["phase"] != "OPEN":
                raise Conflict("A held book cannot issue its own recovery evidence.")
            facts = dict(self._facts(db), format="edge-control-1", captured=_time())
            return dict(evidence=facts, seal=_seal(row["secret"], facts))

    def _compare(self, db, target):
        try:
            facts = self._facts(db)
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
            return dict(ok=False, differences=["financial replay"], expected=target["revision"])
        differences = [k for k in FIELDS if facts[k] != target[k]]
        if facts["settlement_version"] != target["settlement_version"] and "settlement" not in differences:
            differences.append("settlement")
        return dict(ok=not differences, differences=differences, expected=target["revision"],
                    actual=facts["revision"], missing=max(0, target["revision"]-facts["revision"]),
                    cash_delta_paise=facts["cash"]-target["cash"],
                    settlement_gap=target["settlement_version"]-facts["settlement_version"])

    def _status(self, db):
        row = db.execute(select(CONTROL).where(CONTROL.c.account == self.source)
                         .with_for_update(read=True)).mappings().one()
        cols = DECISIONS.c
        history = db.execute(select(cols.version, cols.action, cols.actor, cols.at, cols.note,
                                    cols.phase, cols.checks).where(cols.account == self.source)
                             .order_by(cols.version.desc()).limit(30)).mappings()
        target = row["target"]
        return dict(phase=row["phase"], version=row["version"], maker=row["maker"],
                    captured=target["evidence"]["captured"] if target else None,
                    history=[dict(item) for item in history], team=self.team)

    def status(self):
        with transaction(self.book.engine, False) as db:
            return self._status(db)

    def _record(self, db, row, actor, action, phase, note, checks, key, fingerprint, maker, target):
        version = row["version"]+1
        db.execute(CONTROL.update().where(CONTROL.c.account == self.source).values(
            phase=phase, version=version, maker=maker, target=target))
        db.execute(DECISIONS.insert().values(account=self.source, version=version, action=action,
                   phase=phase, actor=actor, at=_time(), note=note, checks=checks,
                   request_key=key, fingerprint=fingerprint))

    def startup_hold(self):
        """Optional boot fence before any writers, delivery workers or live feeds start."""
        with transaction(self.book.engine) as db:
            row = self._lock(db)
            if row["phase"] == "OPEN":
                self._record(db, row, "system", "isolate", "HELD", "Recovery startup requested",
                             {}, token_hex(16), "", None, None)

    def decide(self, actor, key, action, version, note, receipt=None):
        if not 5 <= len(note.strip()) <= 200 or not note.isprintable():
            raise ValueError("Give a short, single-line reason.")
        fingerprint = _digest_rows([actor, action, version, note, receipt])
        with transaction(self.book.engine) as db:
            row = self._lock(db)
            previous = db.scalar(select(DECISIONS.c.fingerprint).where(
                DECISIONS.c.account == self.source, DECISIONS.c.request_key == key))
            if previous is not None:
                if previous != fingerprint:
                    raise Conflict("Recovery request key reused for a different decision.")
                return dict(self._status(db), replayed=True)
            if version != row["version"]:
                raise Conflict("The recovery state changed. Refresh before deciding.")
            phase, maker, target = row["phase"], row["maker"], row["target"]
            checks = {}
            if receipt is not None and (action not in ("hold", "check") or target):
                raise Conflict("Existing recovery evidence cannot be replaced.")
            if action == "hold" and phase == "OPEN":
                evidence = _verify(row["secret"], receipt)
                current = self.book._row(db, False)
                if (evidence["revision"] < current["revision"]
                        or evidence["settlement_version"] < len(self.settlement._history(db)[1])):
                    raise Conflict("Receipt predates this book. Pause inputs and retain a fresh receipt.")
                phase, maker, target = "HELD", actor, receipt
            elif action == "check" and phase in ("HELD", "BLOCKED"):
                target = target or receipt
                checks = self._compare(db, _verify(row["secret"], target))
                phase, maker = ("REVIEW" if checks["ok"] else "BLOCKED"), maker or actor
            elif action in ("resume", "return") and phase == "REVIEW":
                if self.team and actor == maker:
                    raise Conflict("A different authorized operator must review this recovery.")
                if action == "return":
                    phase = "HELD"
                else:
                    checks = self._compare(db, _verify(row["secret"], target))
                    phase = "OPEN" if checks["ok"] else "BLOCKED"
                    if phase == "OPEN":
                        maker = target = None
            else:
                raise Conflict("Action unavailable in the current recovery state.")
            self._record(db, row, actor, action, phase, note.strip(), checks, key,
                         fingerprint, maker, target)
            return dict(self._status(db), replayed=False)
