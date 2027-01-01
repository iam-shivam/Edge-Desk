"""The accounting fold needs neither a server nor a database."""
from copy import deepcopy
import unittest

from edgedesk.settlement import accounting as model
from edgedesk.settlement.clearing import Clearing, Inconsistent
from edgedesk.trading import oms_core


def entries(qty=40, old=10000, new=9995, sold=0, partial=100):
    """An earlier buy, optional sale, delivery and late repricing."""
    engine, result = Clearing(), []
    original_day = "2026-12-18"
    def apply(kind, day, cmd):
        data = dict(revision=len(result)+1, command=cmd, result=deepcopy(engine.apply(cmd)))
        if kind == "lock":
            data["members"] = engine.batches[-1]["executions"]
        order = len(result)+1
        result.append(dict(seq=order, root=cmd.get("ref"), through=order, day=day, data=data,
                           kind=kind, recorded="2026-12-23T00:00:00+00:00"))
    buy = dict(action="execution", cursor=1, execution="E000001", event="F", ref=None,
               day=original_day, order="O1", symbol="INFY", qty=qty, price=old, side="1")
    apply("fill",original_day,buy)
    if sold:
        apply("fill",original_day,dict(buy, execution="E000002", cursor=2,
                                      side="2", order="O2", qty=sold, price=10100))
    due = "2026-12-21"
    apply("lock",due,dict(action="lock", due=due))
    apply("deliver",due,dict(action="deliver", day=due, batch=1, percent=partial))
    apply("correction", original_day,dict(buy,event="G",execution="E000003",cursor=2+bool(sold),
                                      ref="E000001",day="2026-12-22",price=new))
    return result


class AccountingTests(unittest.TestCase):
    def test_offline_comparison_and_independent_times(self):
        r = model.example()
        self.assertEqual(r["through"],4)
        self.assertEqual(r["original"]["totals"]["cost"],400000)
        self.assertEqual(r["delta"]["cost"],-200)
        self.assertEqual(r["revised"]["settled"]["INR"],-400000)
        self.assertEqual(r["delta"]["settled_cash"],0)
        self.assertEqual(r["revised"]["outstanding"],{"INR":200})
        self.assertEqual(r["changes"][0]["effective"],"2026-12-18")
        self.assertTrue(r["changes"][0]["recorded"].startswith("2026-12-22"))
        self.assertEqual(model.close_time("2026-12-18"),"2026-12-18T18:29:59.999999+00:00")

    def test_late_correction_restates_realized_profit_at_original_trade_date(self):
        facts = entries(100,10000,9900,40)
        r = model.compare(facts,"2026-12-18",2)
        self.assertEqual(r["delta"]["realized"],4000)
        self.assertEqual(r["delta"]["cost"],-6000)
        self.assertEqual(r["delta"]["cash"],10000)
        self.assertEqual(r["revised"]["settled"],{})

    def test_duplicate_or_broken_delivery_cannot_be_counted(self):
        facts = entries()
        self.assertEqual(model.check_deliveries(facts),dict(INFY=40,INR=-400000))
        with self.assertRaises(Inconsistent):
            model.check_deliveries(facts+[facts[2]])
        facts[2]["data"]["result"]["house"]["INR"] -= 1
        with self.assertRaises(Inconsistent):
            model.check_deliveries(facts)

    def test_reject_unbalanced_and_wrong_opening_capital(self):
        account = oms_core.new_account()
        self.assertTrue(model.ledger_ok(account))
        account["journal"][0]["amount"] -= 1
        self.assertFalse(model.ledger_ok(account))
        self.assertFalse(model.ledger_ok(oms_core.new_account(123)))
