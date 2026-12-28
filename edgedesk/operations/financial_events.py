"""Allowlisted event adapters for the three SQL journals. Never export commands or request keys."""
import re
from secrets import token_hex

from edgedesk.operations import observability
from edgedesk.trading import oms_core


def _emit(db, source, kind, ref, payload, *, actor=None, historical=False, trace=None):
    # Local import avoids a dependency cycle between producer and queue stores.
    from edgedesk.operations.outbox import enqueue

    if historical:
        payload["historical"] = True
    else:
        actor = actor or observability.actor()
        trace = trace or observability.trace_id()
    return enqueue(db, source, kind, str(ref), payload, actor=actor, trace_id=trace or token_hex(16))


def _proposal(key):
    # This namespace is reserved for the approval engine. Never expose an API idempotency key.
    match = re.fullmatch(r"approval:([1-9][0-9]{0,18})", key)
    return {"proposal":int(match[1])} if match else {}


def paper(db, source, revision, key, at, command, receipt, accepted, postings, **context):
    action = command["action"] if revision else "genesis"
    if action not in {"genesis", "order", "cancel", "tick", "limits", "halt", "exchange", "algo", "route"}:
        # A rejected unknown action is still a recorded decision, never a metric label.
        action = "other"
    cash = {oms_core.FREE, oms_core.HELD}
    # Reserving or releasing funds moves money between two cash accounts.
    delta = sum(p["amount"] * ((p["debit"] in cash) - (p["credit"] in cash)) for p in postings)
    payload = dict(book="paper", operation=action, revision=revision, accepted=accepted,
                   cash_delta=delta, at=at, **_proposal(key))
    if accepted and command.get("symbol"):
        payload["symbol"] = command["symbol"]
    if accepted and receipt.get("order_id"):
        payload["order_id"] = receipt["order_id"]
    _emit(db, source, "paper." + action, revision, payload, **context)


def settlement(db, source, key, event, **context):
    action = event["kind"].lower()
    if action in {"bonus", "split", "dividend"}:
        action = "action"
    payload = dict(book="settlement", operation=action, version=event["version"],
                   revision=event["revision"], at=event["at"], cash_delta=event.get("cash_delta", 0),
                   scheduled=bool(event.get("scheduled")), **_proposal(key))
    if "symbol" in event:
        payload["symbol"] = event["symbol"]
    _emit(db, source, "settlement." + action, event["version"], payload, **context)


def approval(db, row, operation, **context):
    event = row["event"]
    proposed = row["phase"] == "PROPOSAL"
    kind = "proposed" if proposed else event["status"].lower()
    payload = dict(book="approval", proposal=row["proposal"], operation=operation,
                   at=event["created" if proposed else "decided"], cash_delta=0)
    _emit(db, row["account"], "approval." + kind, row["sequence"], payload,
          actor=event["maker" if proposed else "checker"], **context)
