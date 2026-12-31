"""The simulated gateway and exchange must work without third party packages."""
import asyncio
import copy
import unittest

from edgedesk.trading import fix_wire as wire, fix_gateway as gateway


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.s = gateway.Session()

    def send(self, kind, fields, seq=None):
        if kind in ("D", "F", "G"):
            fields[60] = wire.utc()
        raw = wire.encode(kind, seq or self.s.incoming, fields)
        return [wire.decode(message) for message in self.s.receive(raw)]

    def start(self):
        self.assertEqual(self.send("A", {98: 0, 108: 30})[0][35], "A")

    def buy(self, key="b1", qty=100, px="100.00", tif=1):
        return self.send("D", {11: key, 55: "INFY", 54: 1, 38: qty, 40: 2, 44: px, 59: tif})

    def test_wire_checksums_lengths_and_injection(self):
        good = wire.encode("A", 1, {98: 0, 108: 30})
        self.assertEqual(wire.decode(good)[49], "EDGEDESK")
        for corrupt in [good[:-1], good+good, good.replace(b"PAPER", b"OTHER"),
                        good.replace(b"9=", b"9=9"), b"8=FIX.4.4\x019=9999\x01", b""]:
            with self.assertRaises(wire.ProtocolError):
                wire.decode(corrupt)
        for fields in [{10: 42}, {11: "foo\x0155=TCS"}, {49: "X"}, {11: "a"*257}]:
            with self.assertRaises(wire.ProtocolError):
                wire.encode("D", 1, fields)

    def test_duplicate_tag_in_valid_checksum_frame(self):
        good = wire.encode("A", 1, {98: 0, 108: 30})
        altered = good[:-7].replace(b"108=", b"098=")
        with self.assertRaises(wire.ProtocolError):
            wire.decode(altered + b"10=%03d\x01" % (sum(altered) % 256))
        extra = good[:-7].replace(b"98=0", b"34=2")
        with self.assertRaises(wire.ProtocolError):
            wire.decode(extra + b"10=%03d\x01" % (sum(extra) % 256))

    def test_authentication_sequence_and_logout(self):
        self.assertEqual(self.buy()[0][35], "5")
        self.assertEqual(self.s.broker.state["orders"], [])
        self.s = gateway.Session()
        self.start()
        self.assertEqual(self.send("1", {112: "check"})[0][112], "check")
        self.assertFalse(self.send("0", {}))
        self.assertEqual(self.send("D", {}, 1000)[0][35], "5")
        self.assertEqual(self.s.stage, "CLOSED")
        with self.assertRaises(wire.ProtocolError):
            self.buy()
        self.s = gateway.Session()
        self.assertEqual(wire.decode(self.s.receive(wire.encode("A", 1, sender="UNKNOWN"))[0])[35], "5")

    def test_partial_cancel_and_release(self):
        self.start()
        ack, fill = self.buy()
        self.assertEqual((ack[39], fill[39], fill[14], fill[151]), ("0", "1", "40", "60"))
        self.assertEqual(self.s.snapshot()["summary"]["reserved"], 600000)
        trade, _ = self.send("U1", {11: "flow", 55: "INFY", 54: 2, 38: 10})
        self.assertEqual((trade[14], trade[32]), ("50", "10"))
        cancel = {11: "c", 41: "b1", 55: "INFY", 54: 1, 38: 100}
        report = self.send("F", cancel)[0]
        self.assertEqual((report[39], report[151], report[14]), ("4", "0", "50"))
        state = self.s.snapshot()
        self.assertEqual(state["summary"]["available"], 9500000)
        self.assertEqual(state["summary"]["reserved"], 0)
        self.assertTrue(state["integrity"]["ok"])
        self.assertEqual(self.send("F", {**cancel, 11: "late"})[0][35], "9")
        self.assertEqual(self.s.snapshot()["journal"], state["journal"])

    def test_gaps_preserve_order_and_exact_duplicates_do_not_rematch(self):
        self.start()
        _, (_, order, _), (_, flow, _), *_ = gateway.scenario()
        ahead = wire.encode("U1", 3, flow)
        ask, = self.s.receive(ahead)
        self.assertEqual(wire.payload(wire.decode(ask)), {7:"2",16:"2"})
        self.assertEqual(self.s.receive(ahead), [])
        self.assertEqual(self.s.snapshot()["orders"], [])
        raw = wire.encode("D", 2, {**order, 60:wire.utc()})
        reports = [wire.decode(b) for b in self.s.receive(wire.replay(raw))]
        self.assertEqual([r[32] for r in reports if r.get(150) == "F"], ["40","10"])
        self.assertEqual(self.s.incoming, 4)
        before = copy.deepcopy(self.s.broker.checkpoint())
        self.assertEqual(self.s.receive(wire.replay(ahead)), [])
        self.assertEqual(self.s.stats["duplicates"], 1)
        conflict = wire.encode("U1", 3, {**flow, 38:11}, original=wire.utc())
        self.assertEqual(wire.decode(self.s.receive(conflict)[0])[35], "5")
        self.assertEqual(self.s.broker.checkpoint(), before)

    def test_resend_rebuilds_headers_skips_admin_and_never_posts(self):
        self.start()
        ack, fill = self.buy()
        self.send("1", {112:"test"})
        checkpoint = copy.deepcopy(self.s.broker.checkpoint())
        nxt = self.s.outgoing
        replay = self.send("2", {7:1,16:0})
        self.assertEqual([r[35] for r in replay], ["4","8","8","4"])
        self.assertEqual([r[34] for r in replay], ["1","2","3","4"])
        self.assertEqual([r[36] for r in replay if r[35]=="4"], ["2","5"])
        for original, repeated in zip((ack,fill), replay[1:3]):
            self.assertEqual(repeated[43], "Y")
            self.assertEqual(repeated[122], original[52])
            self.assertEqual(wire.payload(original), wire.payload(repeated))
        self.assertEqual(self.s.outgoing, nxt)
        self.assertEqual(self.s.snapshot()["reconciliation"]["duplicates"], 1)
        self.assertEqual(self.send("2", {7:3,16:200})[0][35], "3")
        self.assertEqual(self.s.broker.checkpoint(), checkpoint)

    def test_gap_fill_cannot_discard_a_buffered_order(self):
        self.start()
        order = gateway.scenario()[1][1]
        self.send("D", order, 4)
        reply, = self.s.receive(wire.encode("4",2,{123:"Y",36:5},original=wire.utc()))
        self.assertEqual(wire.decode(reply)[35], "5")
        self.assertFalse(self.s.broker.matches)
        self.s = gateway.Session()
        self.start()
        self.send("D", order, 4)
        self.s.receive(wire.encode("4",2,{123:"Y",36:4},original=wire.utc()))
        self.assertEqual(self.s.incoming, 5)
        self.assertEqual(self.s.snapshot()["reconciliation"]["shares"], 40)

    def test_actual_wire_reconciliation_handles_missing_changed_and_unknown_fills(self):
        self.start()
        self.s.drop_once = True
        _, fill = self.buy()
        before = copy.deepcopy(self.s.broker.checkpoint())
        compare = lambda: self.s.monitor.compare(self.s.broker.matches)
        self.assertEqual(compare()["rows"][0]["status"], "MISSING")
        self.s.recover_delivery()
        self.assertEqual(compare()["gross"], 400000)
        self.assertEqual(compare()["exceptions"], 0)
        def altered(tags):
            return wire.encode("8",3,{**wire.payload(fill),**tags},sender=wire.SERVER,target=wire.CLIENT)
        self.s.monitor.observe(altered({31:"100.05"}))
        self.assertEqual(compare()["rows"][0]["status"], "CONFLICT")
        self.assertEqual(compare()["rows"][0]["fields"], ["price"])
        self.s.monitor.observe(altered({17:"new-id"}))
        self.assertEqual(compare()["exceptions"], 2)
        self.assertIn("UNEXPECTED", {r["status"] for r in compare()["rows"]})
        self.s.monitor = type(self.s.monitor)()
        self.s.monitor.observe(altered({32:41,14:41}))
        row = compare()["rows"][0]
        self.assertEqual(row["status"], "MISMATCH")
        self.assertEqual(set(row["fields"]), {"qty","cumulative"})
        self.assertEqual(self.s.broker.checkpoint(), before)

    def test_duplicate_and_invalid_order_no_financial_effect(self):
        self.start()
        self.buy()
        before = copy.deepcopy(self.s.broker.state)
        for rejection in (self.buy(), self.buy("bad", 999), self.buy("tick", px="100.01"),
                          self.buy("prec", px="100.0001"), self.buy("fok", 10, "100.00", 4),
                          self.send("D", {11: "short", 55: "INFY", 54: 2, 38: 60, 40: 1, 59: 3})):
            self.assertEqual(rejection[0][39], "8")
        self.assertEqual(self.s.broker.state, before)

    def test_replacement_carries_cumulative_quantity_and_value(self):
        self.start()
        _, first = self.buy()
        fields = {41: "b1", 11: "bad", 55: "INFY", 54: 1, 38: 35, 40: 2, 44: "100.05", 59: 1}
        self.assertEqual(self.send("G", fields)[0][35], "9")
        self.assertEqual(self.s.snapshot()["summary"]["reserved"], 600000)
        replaced, fill = self.send("G", {**fields, 11: "b2", 38: 60})
        self.assertEqual((replaced[150], replaced[41], replaced[14]), ("5", "b1", "40"))
        self.assertEqual((fill[37], fill[39], fill[14], fill[32]), (first[37], "2", "60", "20"))
        self.assertEqual(fill[6], "100.016667")
        self.assertEqual(self.s.snapshot()["summary"]["reserved"], 0)
        self.assertTrue(self.s.snapshot()["integrity"]["ok"])

    def test_market_ioc_split_and_sell(self):
        self.start()
        reports = self.send("D", {11: "m", 55: "INFY", 54: 1, 38: 220, 40: 1, 59: 3})
        self.assertEqual([r[150] for r in reports], ["0", "F", "F", "F", "4"])
        self.assertEqual([r[14] for r in reports], ["0", "40", "100", "200", "200"])
        self.assertEqual(len({r[17] for r in reports}), len(reports))
        _, sale = self.send("D", {11: "s", 55: "INFY", 54: 2, 38: 20, 40: 1, 59: 4})
        self.assertEqual(sale[39], "2")
        self.assertEqual(self.s.snapshot()["positions"][0]["qty"], 180)
        self.assertTrue(self.s.snapshot()["integrity"]["ok"])


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_and_coalesced_frames(self):
        r = asyncio.StreamReader()
        a, b = wire.encode("0", 1), wire.encode("1", 2, {112: "ping"})
        r.feed_data(a[:12])
        task = asyncio.create_task(wire.read_frame(r))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        r.feed_data(a[12:]+b)
        self.assertEqual(await task, a)
        self.assertEqual(await wire.read_frame(r), b)

    async def test_loopback_order_flow(self):
        reports = await gateway.demo(False)
        self.assertEqual(reports[-1][35], "5")
        self.assertEqual([r[32] for r in reports if r.get(150) == "F"], ["40", "10"])

    async def test_clients_do_not_share_a_book(self):
        left, right = await asyncio.gather(gateway.demo(False), gateway.demo(False))
        self.assertEqual(left[2][14], right[2][14])
        self.assertEqual(left[2][37], right[2][37])


if __name__ == "__main__":
    unittest.main()
