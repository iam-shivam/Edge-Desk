"""Trade correction, bust and independent venue drop-copy scenarios without a database."""
from copy import deepcopy
import json
import unittest

from edgedesk.trading import fix_gateway as gateway, fix_wire as wire


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.s = gateway.Session()
        self.send("A", {98:0,108:30})

    def send(self, kind, fields):
        if kind in ("D","G","F"):
            fields = {**fields, 60:wire.utc()}
        replies = self.s.receive(wire.encode(kind,self.s.incoming,fields))
        self.assertTrue(self.s.snapshot()["integrity"]["ok"])
        return [wire.decode(raw) for raw in replies]

    def restore(self):
        before = self.s.snapshot()
        self.s = gateway.Session.restore(json.loads(json.dumps(self.s.checkpoint())), self.s.frames)
        self.assertEqual(before, self.s.snapshot())

    def edit(self, key, qty=None, price=None):
        fields = {11:"adj"+str(self.s.incoming),19:key,150:"H",58:"Venue reversal"}
        if qty is not None:
            fields.update({150:"G",32:qty,31:price,58:"Booking error"})
        return self.send("U3", fields)[0]

    def order(self, name="X", qty=100, side=1, limit="100.00"):
        tags = {11:name,55:"INFY",54:side,38:qty,40:2,44:limit,59:1}
        return self.send("D",tags)

    def test_chain_bust_replay_and_immutable_cash_entries(self):
        for kind,fields,_ in gateway.scenario()[1:4]:
            self.send(kind,fields)
        old = deepcopy(self.s.broker.state["journal"])
        report = self.edit("E000003",10,"99.95")
        self.assertEqual((report[150],report[19],report[14],report[6]),("G","E000003","50","99.990000"))
        self.assertEqual(self.s.snapshot()["summary"]["available"],9500050)
        self.assertEqual(self.s.broker.state["journal"][:len(old)],old)
        self.restore()
        self.assertEqual(self.edit("E000003")[35],"j")
        amended = self.edit(report[17],10,"99.90")
        self.assertEqual(amended[19], report[17])
        rev = self.edit(amended[17])
        self.assertEqual((rev[150],rev[19],rev[14],rev[151]),("H",amended[17],"40","0"))
        self.assertEqual(self.edit(rev[17])[35],"j")
        before = deepcopy(self.s.broker.checkpoint())
        original = self.s.inbox[self.s.incoming-2]
        self.assertEqual(self.s.receive(wire.replay(original)),[])
        self.s.resend(int(report[34]),int(rev[34]))
        self.assertEqual(before,self.s.broker.checkpoint())
        v = self.s.snapshot()
        self.assertEqual(v["summary"]["available"],9600000)
        self.assertEqual(v["reconciliation"]["shares"],40)
        self.assertEqual(v["drop_copy"]["active"],1)
        self.assertEqual(v["drop_copy"]["sequence"],5)
        self.assertEqual(v["drop_copy"]["differences"],[])
        self.restore()

    def test_adjust_cost_after_sale_and_reject_short_position(self):
        buy = self.order(qty=40)[1]
        sell = self.order("sale",20,2,"99.95")[1]
        self.assertEqual(self.s.snapshot()["summary"]["realized"],-100)
        revised = self.edit(buy[17],40,"99.90")
        self.assertEqual(self.s.snapshot()["summary"]["realized"],100)
        self.assertEqual(self.s.snapshot()["positions"][0]["cost"],199800)
        before = deepcopy(self.s.broker.state)
        self.assertEqual(self.edit(revised[17])[35],"j")
        self.assertEqual(self.s.broker.state,before)
        self.assertEqual(self.edit(sell[17])[150],"H")
        self.assertEqual(self.edit(revised[17])[150],"H")
        self.assertFalse(self.s.snapshot()["positions"])
        self.assertEqual(self.s.snapshot()["summary"]["cash"],10000000)
        self.restore()

    def test_working_reservations_and_invalid_adjustments(self):
        fill = self.order()[1]
        for qty,price in [(1000,"100.00"),(40,"100.00"),(40,"100.05"),(1,"99.91"),(0,"100.00")]:
            self.assertEqual(self.edit(fill[17],qty,price)[35],"j")
        price = self.edit(fill[17],40,"99.95")
        self.assertEqual(self.s.snapshot()["summary"]["reserved"],600000)
        size = self.edit(price[17],35,"99.95")
        self.assertEqual((size[39],size[151]),("4","0"))
        self.assertEqual(self.s.snapshot()["summary"]["reserved"],0)
        self.assertEqual(self.s.snapshot()["positions"][0]["qty"],35)
        self.assertEqual(self.s.snapshot()["drop_copy"]["sequence"],3)
        self.restore()

    def test_replacement_original_ticket_and_legacy_checkpoint(self):
        first = self.order()[1]
        self.send("G",{11:"B",41:"X",55:"INFY",54:1,38:60,40:2,44:"100.05",59:1})
        legacy = self.s.checkpoint()
        legacy.pop("copies")
        legacy["broker"].pop("origins")
        legacy["broker"].pop("marks")
        self.s = gateway.Session.restore(json.loads(json.dumps(legacy)), self.s.frames)
        self.assertEqual(self.s.broker.origins[first[17]],1)
        self.assertEqual(self.s.snapshot()["drop_copy"]["sequence"],2)
        self.assertEqual(self.edit(first[17],40,"100.05")[35],"j")
        report = self.edit(first[17],40,"99.95")
        self.assertEqual(report[14],"60")
        self.assertEqual(self.s.snapshot()["orders"][0]["value"],599900)
        self.assertEqual(self.s.snapshot()["drop_copy"]["differences"],[])
        self.restore()

    def test_drop_copy_detects_missing_primary_and_corrupt_copy_without_posting(self):
        self.s.drop_once = True
        fill = self.order()[1]
        msg = wire.decode(self.s.copies[0].encode("ascii"))
        self.assertEqual((msg[49],msg[56],msg[34],msg[17]),("VENUE","DROP","1",fill[17]))
        self.assertEqual(self.s.snapshot()["risk"]["level"],"BREAK")
        self.s.recover_delivery()
        self.assertEqual(self.s.snapshot()["risk"]["level"],"NORMAL")
        before = deepcopy(self.s.broker.state)
        self.s.observer.observe(wire.encode("8",1,{**wire.payload(msg),31:"99.90"},sender="VENUE",target="DROP"))
        self.assertEqual(self.s.snapshot()["drop_copy"]["differences"][0]["issues"],["Drop copy conflict"])
        self.assertEqual(self.s.broker.state,before)

    def test_marks_are_isolated_and_include_outstanding_exposure(self):
        self.order()
        before = deepcopy(self.s.broker.state)
        self.assertEqual(self.s.snapshot()["risk"]["gross"],1000000)
        for i,(px,level) in enumerate([("40.00","WATCH"),("25.00","BREACH"),("100.00","NORMAL")]):
            self.send("U4",{11:"M"+str(i),55:"INFY",31:px})
            self.assertEqual(self.s.snapshot()["risk"]["level"],level)
            self.assertEqual(before,self.s.broker.state)
            self.restore()
