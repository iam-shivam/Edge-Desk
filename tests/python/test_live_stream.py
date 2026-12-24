"""No broker login or market hours needed. Real Redis tests live in test_stream_bus."""
import json
import os
import struct
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from edgedesk.streaming import market_pipe as pipe
from edgedesk.market.research import SYMS, IST
from edgedesk.streaming.live_stream import LiveStream
from edgedesk.streaming.stream_bus import EventBus

AT = datetime(2026,12,23,10,1,tzinfo=IST)


def kite_packet(symbol="INFY", price=104005, volume=124):
    pkt = bytearray(184)
    struct.pack_into("!III", pkt, 0, SYMS[symbol], price, 8)
    struct.pack_into("!I", pkt, 16, volume)
    struct.pack_into("!I", pkt, 60, int(AT.timestamp()))
    return struct.pack("!H",len(pkt))+pkt


class QuoteTests(unittest.TestCase):
    def test_workspace_poll_uses_only_matching_public_quote_fields(self):
        class Terminal:
            LOCK = threading.Lock()
        for source, field, feed in (("kite", "quotes", pipe.POLL), ("public", "board", pipe.PUBLIC),
                                    ("monetry", "ticks", pipe.ANGEL)):
            with self.subTest(source=source):
                store = type("Store", (), {"source": source})()
                live = LiveStream(store, bus=EventBus("unit", ""), clock=lambda: AT)
                live.shared_quotes = True
                row = dict(price=99.90, stamp=(AT-timedelta(seconds=1)).isoformat(), owner="private")
                Terminal.STATE = {"source": "other", "ledger": "private", field: {"INFY": row, "XYZ": row}}
                self.assertIsNone(live._poll_snapshot(Terminal, None))
                self.assertEqual(live.frame()["cursor"], 0)
                Terminal.STATE["source"] = source
                last = live._poll_snapshot(Terminal, None)
                self.assertEqual(last, {"INFY": {"price": 99.90, "stamp": row["stamp"]}})
                live._poll_snapshot(Terminal, last)
                self.assertEqual(live.frame()["bus"]["duplicates"], 0)
                row.update(price=100.05, stamp=AT.isoformat())
                live._poll_snapshot(Terminal, last)
                frame = live.frame()
                self.assertEqual(frame["cursor"], 2)
                self.assertEqual(frame["quotes"][0]["feed"], feed)
                self.assertEqual(frame["quotes"][0]["price"], 10005)
                self.assertNotIn("private", json.dumps(frame))

    def test_home_monetry_remains_callback_driven(self):
        class Store:
            source = "monetry"
        live = LiveStream(Store(), bus=EventBus("unit", ""), clock=lambda: AT)
        with patch.object(live, "_accounts", live.quit.wait):
            live.start()
            try:
                self.assertEqual(len(live.threads), 1)
                live.market({"INFY": dict(price=101.0, stamp=AT.isoformat())})
                self.assertEqual(live.frame()["quotes"][0]["feed"], pipe.ANGEL)
            finally:
                live.close()

    def test_kite_connect_full_equity_frame(self):
        packet = struct.pack("!H",2)+kite_packet()+kite_packet("SBIN")
        events = pipe.decode_kite(packet,AT)
        self.assertEqual([e["symbol"] for e in events],["INFY","SBIN"])
        self.assertEqual(events[0]["price"],104005)
        self.assertEqual(events[0]["volume"],8)
        self.assertEqual(events[0]["at"],pipe.stamp(AT))
        for frame in (b"\0", '{"type":"order","data":{}}', b"\0\0"):
            self.assertEqual(pipe.decode_kite(frame,AT),[])
        for invalid in (packet[:-1],packet+b"x",b"\x00\x01\x00"):
            with self.assertRaises(ValueError):
                pipe.decode_kite(invalid,AT)

    def test_simulation_is_isolated_and_repeatable(self):
        self.assertEqual(pipe.example(),pipe.example())
        snapshot=pipe.example()
        self.assertEqual(len(snapshot["quotes"]),6)
        self.assertTrue(all(e["simulated"] for e in snapshot["events"]))
        json.dumps(snapshot,allow_nan=False)

    def test_replay_staleness_and_gaps(self):
        class Store:
            source="public"
        when=[AT]
        live=LiveStream(Store(),bus=EventBus("unit","",capacity=2),clock=lambda:when[0])
        def mark(symbol,value,at=AT):
            live.market({symbol:dict(price=value,stamp=at.isoformat())})
        mark("INFY",10.05)
        mark("INFY",10.05)
        mark("INFY",15,AT-timedelta(minutes=1))
        mark("INFY",15,AT+timedelta(hours=1))
        mark("XYZ",45)
        first=live.frame()
        self.assertEqual(first["cursor"],1)
        self.assertEqual(first["bus"]["duplicates"],1)
        self.assertEqual(first["ignored"],2)
        self.assertEqual(first["quotes"][0]["price"],1005)
        self.assertTrue(first["quotes"][0]["delayed"])
        self.assertFalse(first["quotes"][0]["stale"])
        mark("TCS",12)
        mark("SBIN",40)
        when[0]+=timedelta(minutes=7)
        self.assertTrue(live.frame()["gap"])
        self.assertTrue(live.frame()["quotes"][0]["stale"])
        self.assertEqual([q["seq"] for q in live.frame(1,live.session)["events"]],[2,3])
        self.assertTrue(live.frame(3,"old")["gap"])
        self.assertEqual(live.frame(3,live.session)["events"],[])
        live.close()


try:
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    import httpx
    from edgedesk.trading.paper_store import PaperStore, database_engine
    from edgedesk.web.paper_api import create_app, API
except (ImportError,RuntimeError):
    if os.getenv("EDGE_REQUIRE_API"): raise
    TestClient=None


@unittest.skipUnless(TestClient,"Install requirements-test.txt for local stream API")
class StreamApiTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=PaperStore(database_engine(Path(temp.name)/"stream.db"),clock=lambda:AT)
        self.app=create_app(store=self.store,run_dashboard=False,bus=EventBus("test",""))
        self.origin="http://127.0.0.1:8787"
        self.client=self.enterContext(TestClient(self.app,base_url=self.origin))
        self.headers={"origin":self.origin,"host":"127.0.0.1:8787"}

    def test_websocket_boundaries_and_replay(self):
        url="/ws/v1/stream"
        for headers in ({},{"host":"127.0.0.1:8787","origin":"http://bad.example"},
                        {"host":"remote","origin":"http://remote"}):
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(url,headers=headers):
                    self.fail("Untrusted origin")
        with self.client.websocket_connect(url,headers=self.headers) as ws:
            first=ws.receive_json()
            current=ws.receive_json()
            self.assertGreater(current["cursor"],first["cursor"])
            self.assertEqual(len(current["quotes"]),6)
            self.assertNotIn("csrf",current)
        with self.client.websocket_connect(url+"?session="+first["session"]+"&cursor="+str(first["cursor"]),
                                           headers=self.headers) as ws:
            resume=ws.receive_json()
            self.assertFalse(resume["gap"])
            self.assertEqual(resume["events"][0]["seq"],first["cursor"]+1)
            ws.send_text("order")
            self.assertEqual(ws.receive()["code"],1008)
        self.assertEqual(self.store.read()["revision"],0)

    def test_committed_decisions_including_rejection(self):
        for qty in (1,100000):
            self.store.submit(str(qty),dict(action="order",symbol="INFY",kind="MARKET",qty=qty,side="BUY"))
        self.assertEqual(len(self.store.stream_updates()),2)
        self.assertEqual(len(self.store.stream_updates(1)),1)
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            frame=self.client.get("/api/v1/stream").json()
            if frame["reconciliation"]["revision"]==2 and sum(
                    item["type"]=="account" for item in frame["events"])==2: break
            time.sleep(.15)
        self.assertEqual(frame["reconciliation"]["revision"],2)
        self.assertTrue(frame["reconciliation"]["ok"])
        decisions=[e for e in frame["events"] if e["type"]=="account"]
        self.assertEqual([e["accepted"] for e in decisions],[True,False])
        self.assertNotIn("intent",decisions[0])
        self.assertNotIn("command",decisions[0])

    def test_read_only_statement(self):
        before=self.client.get(API).json()
        data={"csv_text":"symbol,qty,amount_inr\nCASH,0,100000.00"}
        uri=API+"/statement"
        self.assertEqual(self.client.post(uri,json=data).status_code,403)
        headers={"X-Edge-CSRF":before["csrf"]}
        response=self.client.post(uri,json=data,headers=headers)
        self.assertTrue(response.json()["ok"])
        data["csv_text"]=data["csv_text"].replace("100000.00","99999.99")
        result=self.client.post(uri,json=data,headers=headers).json()
        self.assertEqual(result["differences"][0]["delta_paise"],-1)
        self.assertEqual(result["revision"],before["revision"])
        self.assertEqual(self.client.get(API).json(),before)
        self.assertEqual(self.client.post(uri,json={"csv_text":"bad"},headers=headers).status_code,422)

    def test_kite_subscription_is_read_only(self):
        class Socket:
            def __init__(self):
                self.sent=[]
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def send(self,msg):self.sent.append(json.loads(msg))
            def recv(self,timeout):
                stop.set()
                return b"\x00\x01"+kite_packet()
        sock=Socket()
        stop=threading.Event()
        frames=[]
        with patch.dict(os.environ,EDGE_KITE_API_KEY="example",EDGE_KITE_ACCESS_TOKEN="not-a-key"), \
              patch("websockets.sync.client.connect",return_value=sock), patch.object(pipe,"now",return_value=AT):
            pipe.kite_loop(stop,frames.append,lambda _:None)
        self.assertEqual([v["a"] for v in sock.sent],["subscribe","mode"])
        self.assertEqual(sock.sent[1]["v"][0],"full")
        self.assertEqual(frames[0]["symbol"],"INFY")
        self.assertNotIn("not-a-key",json.dumps(frames))
