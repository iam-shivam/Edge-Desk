"""Event delivery contract. Real Redis is opt-in and uses a unique namespace."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from edgedesk.streaming import stream_bus as sb


def quote(i):
    return {"type":"quote", "symbol":"INFY", "key":"quote-" + str(i), "price":100+i}


class BusTests(unittest.TestCase):
    def test_cursor_retention_duplicates_and_reset(self):
        bus = sb.EventBus("test", "", capacity=2)
        self.assertTrue(bus.publish(quote(1)))
        self.assertFalse(bus.publish(quote(1)))
        bus.publish(quote(2))
        bus.publish(quote(3))
        self.assertTrue(bus.read()["gap"])
        self.assertFalse(bus.read(1)["gap"])
        self.assertEqual([e["seq"] for e in bus.read(1)["events"]], [2,3])
        self.assertEqual(bus.read(3), dict(events=[], cursor=3, gap=False))
        self.assertTrue(bus.read(30)["gap"])
        self.assertEqual(bus.status()["duplicates"], 1)
        self.assertEqual(bus.status()["queued"], 0)
        self.assertTrue(bus.publish(quote(1)))  # previous key evicted
        bus.close()
        self.assertFalse(bus.publish(quote(8)))

    def test_isolation_and_parallel_delivery(self):
        bus = sb.EventBus("test", "")
        original = dict(quote(1), seq=99, nested=[1])
        bus.publish(original)
        original["nested"].append(2)
        bus.read()["events"][0]["nested"].append(3)
        self.assertEqual(bus.read()["events"][0]["nested"], [1])
        with ThreadPoolExecutor(6) as pool:
            accepted = list(pool.map(bus.publish, [quote(i) for i in range(1,41)] * 4))
        self.assertEqual(sum(accepted), 39)
        self.assertEqual([item["seq"] for item in bus.read()["events"]], list(range(1,41)))
        self.assertEqual(bus.status()["mode"], "memory")
        for event in ({}, {"type":"order","key":"abc"}, dict(quote(4),price=float("nan"))):
            with self.assertRaises(ValueError):
                bus.publish(event)

    def test_fallback_and_retry_without_blocking_producers(self):
        bus = sb.EventBus("offline", "redis://:private@example", capacity=2)
        entered, release = Event(), Event()
        def broken(_):
            entered.set()
            release.wait(4)
            raise ConnectionError("Private password: private")
        with patch.object(sb, "_connect", side_effect=broken) as connect, \
                patch.object(sb, "monotonic", return_value=5) as clock, ThreadPoolExecutor(2) as pool:
            future = pool.submit(bus.pump)
            self.assertTrue(entered.wait(2))
            try:
                for i in range(3):
                    self.assertTrue(pool.submit(bus.publish, quote(i)).result(timeout=1))
                self.assertEqual(bus.read()["cursor"], 3)
            finally:
                release.set()
            future.result(timeout=3)
            bus.pump()
            self.assertEqual(connect.call_count, 1)
            clock.return_value = 7
            bus.pump()
            self.assertEqual(connect.call_count, 2)
        status = bus.status()
        self.assertFalse(status["connected"])
        self.assertEqual(status["queued"], 2)
        self.assertEqual(status["dropped"], 1)
        self.assertNotIn("private", json.dumps(status))


class RedisContract:
    def setUp(self):
        self.namespace = "edge-test:" + uuid4().hex
        self.bus = sb.EventBus(self.namespace, self.url, capacity=4)
        self.addCleanup(self.bus.close)

    def flush(self):
        for _ in range(3):
            self.bus.pump()
        self.assertTrue(self.bus.status()["connected"], self.bus.status()["last_error"])
        self.assertEqual(self.bus.status()["queued"], 0)

    def test_projection_and_bounded_replay(self):
        for i in range(6):
            self.bus.publish(quote(i))
            self.flush()
        account = dict(type="account", key="account-1", revision=1)
        self.bus.publish(account)
        self.flush()
        self.assertEqual(self.client.xlen(self.bus.stream), 4)
        self.assertEqual(self.client.hlen(self.bus._seen), 4)
        self.assertEqual(self.client.llen(self.bus._order), 4)
        self.assertEqual(self.bus.status()["mirrored"], 7)
        self.assertEqual(self.bus.status()["processed"], 7)
        self.assertEqual(self.client.xpending(self.bus.stream, sb.GROUP)["pending"], 0)
        latest = self.client.hgetall(self.bus.latest)
        self.assertEqual(json.loads(latest["quote:INFY"])["price"], 105)
        self.assertEqual(json.loads(latest["account"])["revision"], 1)
        self.bus.close()
        self.bus = sb.EventBus(self.namespace, self.url, capacity=4)
        self.addCleanup(self.bus.close)
        self.assertTrue(self.bus.publish(account))
        self.flush()
        self.assertEqual(self.bus.status()["mirrored"], 0)
        self.assertEqual(self.client.xlen(self.bus.stream), 4)

    def test_recover_unacknowledged_entries_before_new_work(self):
        self.flush()
        self.client.xadd(self.bus.stream, {"data":json.dumps(quote(1))})
        self.client.xreadgroup(sb.GROUP, sb.CONSUMER, {self.bus.stream:">"})
        self.assertEqual(self.client.xpending(self.bus.stream,sb.GROUP)["pending"], 1)
        self.bus.publish(quote(2))
        self.flush()
        self.assertEqual(self.client.xpending(self.bus.stream,sb.GROUP)["pending"], 0)
        self.assertEqual(json.loads(self.client.hget(self.bus.latest, "quote:INFY"))["price"], 102)
        self.assertEqual(self.bus.status()["processed"], 2)


class FakeStreams(RedisContract, unittest.TestCase):
    url = "redis://simulated"

    def setUp(self):
        try:
            import fakeredis
        except ImportError:
            self.skipTest("Install fakeredis for the offline Streams contract")
        self.client = fakeredis.FakeRedis(decode_responses=True)
        self.enterContext(patch.object(sb, "_connect", return_value=self.client))
        super().setUp()

    def test_ack_timeout_replays_without_second_append(self):
        self.bus.publish(quote(1))
        with patch.object(self.client, "xack", side_effect=TimeoutError()), \
                patch.object(sb, "monotonic", return_value=1):
            self.bus.pump()
        self.assertFalse(self.bus.status()["connected"])
        self.assertEqual(self.client.xpending(self.bus.stream, sb.GROUP)["pending"], 1)
        self.flush()
        self.assertEqual(self.client.xpending(self.bus.stream, sb.GROUP)["pending"], 0)
        self.assertEqual(self.client.xlen(self.bus.stream), 1)
        self.assertEqual(self.bus.status()["processed"], 1)


@unittest.skipUnless(os.getenv("EDGE_TEST_REDIS_URL"), "Optional real Redis contract")
class RealStreams(RedisContract, unittest.TestCase):
    url = os.getenv("EDGE_TEST_REDIS_URL")

    def setUp(self):
        super().setUp()
        self.client = sb._connect(self.url)
        self.addCleanup(self.client.close)
        self.addCleanup(self.client.delete, self.bus.stream, self.bus.latest,
                        self.bus._seen, self.bus._order)
