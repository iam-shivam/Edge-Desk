"""Offline checks for the versioned lifecycle fold and independent margin view."""
from copy import deepcopy
import unittest

from edgedesk.settlement import lifecycle as model
from edgedesk.settlement.clearing import Clearing, Inconsistent


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.src = Clearing()
        self.state = model.empty()

    def send(self, **cmd):
        receipt = deepcopy(self.src.apply(cmd))
        envelope = model.event_for(dict(revision=self.state["journal_revision"]+1, event=cmd, receipt=receipt))
        if envelope["kind"] == "lock":
            envelope["data"]["members"] = self.src.batches[-1]["executions"]
        event = model.consume(self.state, envelope)
        r = model.risk_view(self.state)
        source = self.src.report("2026-12-21")
        self.assertEqual((r["traded"],r["settled"],r["outstanding"]),
                         (source["audit"]["effective"],source["settled"],source["outstanding"]))
        return event

    def trade(self, key, qty, price, side="1", ref=None, event="F"):
        return self.send(action="execution",cursor=key,execution=f"E{key:06}",order="O1" if side=="1" else "O2",
                         day="2026-12-18",symbol="INFY",side=side,qty=qty,price=price,event=event,ref=ref)

    def test_half_delivery_never_doubles_market_risk(self):
        view = model.example()
        self.assertEqual(view["risk"]["market"],400000)
        self.assertEqual(view["settled"],dict(INFY=20,INR=-200000))
        self.assertEqual(view["settled"],view["outstanding"])
        self.assertEqual(view["risk"]["initial"],100000)

    def test_net_batch_has_all_participants_but_only_one_cash_leg(self):
        self.trade(1,100,10000)
        self.trade(2,40,10100,side="2")
        self.send(action="lock",due="2026-12-21")
        delivery = self.send(action="deliver",batch=1,day="2026-12-21",percent=50)
        self.assertEqual(delivery["orders"],["O1","O2"])
        self.assertEqual(delivery["movement"],{"INR":-298000,"INFY":30})
        r = model.risk_view(self.state)
        self.assertEqual((r["risk"]["market"],r["risk"]["realized"]),(600000,4000))

    def test_amendment_revalues_later_sale_and_retains_root(self):
        self.trade(1,100,10000)
        self.trade(2,40,10100,side="2")
        corrected = self.trade(3,100,9900,ref="E000001",event="G")
        r = model.risk_view(self.state)
        self.assertEqual(corrected["root"],"E000001")
        self.assertEqual(r["positions"]["INFY"],dict(qty=60,cost=594000))
        self.assertEqual(r["risk"]["realized"],8000)
        self.trade(4,40,10100,side="2",ref="E000002",event="H")
        busted = self.trade(5,100,9900,ref="E000003",event="H")
        self.assertEqual(busted["root"],"E000001")
        self.assertEqual(model.risk_view(self.state)["positions"],{})

    def test_unknown_schema_missing_sequence_and_unbalanced_movement(self):
        with self.assertRaises(Inconsistent):
            model.consume(self.state,dict(version=2,kind="broker",data={}))
        with self.assertRaises(Inconsistent):
            model.consume(self.state,dict(version=1,kind="calendar",
                data=dict(command={"action":"calendar"},result={},revision=3)))
        self.state["traded"] = {"INR":100}
        with self.assertRaises(Inconsistent):
            model.risk_view(self.state)
