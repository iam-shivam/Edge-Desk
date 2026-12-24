"""Immutable valuations with one current revision per account and IST date."""
from sqlalchemy import func, select

from edgedesk.accounts.team_access import BOOK, CONTROL
from edgedesk.settlement import portfolio_nav
from edgedesk.settlement.case_store import _digest
from edgedesk.settlement.servicing_store import _public
from edgedesk.trading.paper_store import Conflict, transaction


class NavStore:
    def __init__(self, service):
        self.service = service

    def _current(self, db):
        service = self.service
        n = service.nav.c
        latest = select(func.max(n.id)).where(n.account == service.source).group_by(n.as_of)
        return db.execute(select(service.nav).where(n.account == service.source, n.id.in_(latest))
                          .order_by(n.as_of)).mappings().all()

    @staticmethod
    def _summary(row):
        data = row["report"]
        perf = {k:v for k,v in data["performance"].items() if k != "attribution"}
        return dict(id=row["id"], as_of=row["as_of"], actor=row["actor"], created=row["created"],
                    nav=data["nav"], pnl=data["pnl"], performance=perf)

    def _calculate(self, db, actor, snapshot, body=None):
        service = self.service
        book, quotes, clock = snapshot
        history = self._current(db)
        items = [_public(row) for row in service._rows(db)]
        today = book["today"]
        if body and body["today"] != today:
            raise Conflict("The IST valuation date changed. Refresh and verify the new day's prices.")
        versions = dict(revision=book["revision"], version=book["version"],
                        action_version=sum(item["version"] for item in items),
                        snapshot_version=history[-1]["id"] if history else 0)
        if body and any(body[k] != v for k, v in versions.items()):
            raise Conflict("Holdings, benefits or saved valuations changed. Refresh the portfolio.")
        if history and history[-1]["as_of"] > today:
            raise Conflict("The last saved valuation is ahead of the current clock.")
        report = portfolio_nav.calculate(book, quotes, items, (body or {}).get("marks"),
                                         [r["report"] for r in history if r["as_of"] < book["as_of"]])
        if book["as_of"] != today:
            report.update(complete=False, nav=None, performance=None)
        for item in items:
            if item["status"] == "review" and item["record_date"] <= today:
                report["warnings"].append(f"{item['reference']} requires review. Its benefit is excluded.")
        return dict(versions, today=today, team=bool(service.identity), can_save=actor["role"] in CONTROL,
                    report=report, history=[self._summary(r) for r in reversed(history)])

    def listing(self, principal):
        return self.preview(principal, None)

    def preview(self, principal, body):
        service = self.service
        with transaction(service.engine, False) as db:
            actor = service._actor(db, principal, BOOK)
            return self._calculate(db, actor, service._snapshot(db), body)

    def _detail(self, db, snapshot_id):
        service = self.service
        n = service.nav.c
        row = db.execute(select(service.nav).where(n.account == service.source,
                         n.id == snapshot_id)).mappings().first()
        if not row:
            raise LookupError("Snapshot unavailable.")
        return {k:v for k,v in row.items() if k != "account"}

    def detail(self, principal, snapshot_id):
        with transaction(self.service.engine, False) as db:
            self.service._actor(db, principal, BOOK)
            return self._detail(db, snapshot_id)

    def save(self, principal, key, body):
        service = self.service
        fingerprint = _digest(["nav", body])
        with service._write() as db:
            actor = service._actor(db, principal, CONTROL)
            snapshot = service._snapshot(db)
            prior = service._prior(db, actor, key, fingerprint)
            if prior:
                state = self._calculate(db, actor, snapshot)
                original = self._detail(db, prior["snapshot_id"])
                return dict(state, report=original["report"], id=original["id"],
                            message=prior["message"], replayed=True)
            state = self._calculate(db, actor, snapshot, body)
            report = state["report"]
            if not report["complete"]:
                raise Conflict("Resolve valuation warnings before saving a snapshot.")
            now = snapshot[2].isoformat()
            data = dict(as_of=state["today"], actor=actor["username"], created=now,
                        action_version=state["action_version"], report=report)
            result = db.execute(service.nav.insert().values(account=service.source, **data))
            snapshot_id = result.inserted_primary_key[0]
            message = "Portfolio snapshot saved."
            service._receipt(db, actor, key, fingerprint, message, snapshot_id)
            latest = self._summary(dict(data, id=snapshot_id))
            daily = [r for r in state["history"] if r["as_of"] != state["today"]]
            return dict(state, id=snapshot_id, snapshot_version=snapshot_id,
                        history=[latest, *daily], message=message, replayed=False)
