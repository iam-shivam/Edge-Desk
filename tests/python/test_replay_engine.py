"""Replay execution checks on single-session, fictional bars. Money is paise."""
from collections import Counter
from copy import deepcopy
import json
import random
import unittest

from edgedesk.backtesting.replay_engine import simulate


SETTINGS = dict(capital=1_000_000, fee_bps=0, slippage_bps=0, loss_bps=10_000,
                participation_bps=10_000, latency=0)


def bar(opening=1000, close=None, volume=100):
    close = opening if close is None else close
    return dict(open=opening, high=max(opening, close), low=min(opening, close),
                close=close, volume=volume)


def order(after=1, qty=1, side="BUY", kind="MARKET", price=None):
    return dict(after=after, action="order", side=side, qty=qty, kind=kind, price=price)


def cancel(after, order_id):
    return dict(after=after, action="cancel", order_id=order_id)


def run(bars, commands, cursor=None, **settings):
    return simulate(bars, commands, SETTINGS | settings, len(bars) if cursor is None else cursor)


class ReplayEngineTests(unittest.TestCase):
    def test_causal_prefix_and_additional_latency(self):
        bars = [bar(), bar(1100), bar(1200), bar(1400)]
        commands = [order(), order(3, side="SELL")]
        prefix = run(bars, commands, 2, latency=1)
        self.assertEqual(prefix["fills"], [])
        self.assertEqual(len(prefix["orders"]), 1)
        self.assertEqual(prefix["orders"][0]["eligible_bar"], 3)
        self.assertEqual(prefix, run(bars[:2] + [bar(2000, 3000, 0), bar(1)], commands[:1], 2, latency=1))
        done = run(bars, commands, latency=1)
        self.assertEqual([(x["bar"], x["price"]) for x in done["fills"]], [(3, 1200)])
        self.assertEqual(done["curve"][:2], prefix["curve"])
        self.assertEqual(done["orders"][1]["status"], "EXPIRED")
        self.assertEqual(done["summary"]["qty"], 1)
        self.assertEqual(done["summary"]["unrealized"], 200)

    def test_prior_volume_fifo_partial_cancel_and_no_same_bar_execution(self):
        bars = [bar(volume=11), bar(volume=1), bar(volume=80), bar()]
        commands = [order(qty=4), order(qty=5), cancel(3, 2)]
        pending = run(bars, commands, 2, participation_bps=5000)
        self.assertEqual([(f["order_id"], f["qty"]) for f in pending["fills"]], [(1, 4), (2, 1)])
        self.assertEqual(pending["orders"][1]["status"], "PARTIAL")
        self.assertEqual(pending["summary"]["reserved"], 4000)
        self.assertEqual(pending["summary"]["available"], 991000)
        revised = run([bars[0], bar(close=1100, volume=800), *bars[2:]], commands, 2, participation_bps=5000)
        self.assertEqual(revised["fills"], pending["fills"])
        complete = run(bars, commands, participation_bps=5000)
        self.assertEqual(complete["orders"][1]["status"], "CANCELLED")
        self.assertEqual(complete["summary"]["reserved"], 0)
        self.assertEqual(complete["fills"], pending["fills"])

    def test_slipped_open_limit_protection_and_no_intrabar_path(self):
        bars = [bar(), bar(1000, 890), bar(980, 1100), bar(1100), bar(1200)]
        commands = [order(kind="LIMIT", price=1000), order(3, side="SELL", kind="LIMIT", price=1100)]
        out = run(bars, commands, slippage_bps=100)
        self.assertEqual([(f["bar"], f["price"]) for f in out["fills"]], [(3, 990), (5, 1188)])
        self.assertEqual(out["summary"]["pnl"], 198)
        self.assertEqual(out["summary"]["qty"], 0)

    def test_stop_open_trigger_survives_missing_volume_and_reversal(self):
        bars = [bar(volume=None), bar(1200, volume=1), bar(980), bar(790)]
        commands = [order(kind="STOP", price=1150), order(3, side="SELL", kind="STOP", price=850)]
        pending = run(bars, commands, 2)
        self.assertTrue(pending["orders"][0]["triggered"])
        self.assertEqual(pending["fills"], [])
        out = run(bars, commands)
        self.assertEqual([f["price"] for f in out["fills"]], [980, 790])
        self.assertEqual(out["summary"]["realized"], -190)

    def test_fees_average_cost_and_realized_remainder(self):
        bars = [bar(10000), bar(10000), bar(12000, 11000), bar(11000)]
        commands = [order(qty=4), order(2, 2, "SELL"), order(3, 2, "SELL")]
        part = run(bars, commands, 3, slippage_bps=100, fee_bps=25)
        self.assertEqual([(f["price"], f["fee"]) for f in part["fills"]], [(10100, 101), (11880, 59)])
        self.assertEqual(part["summary"]["fees"], 160)
        self.assertEqual(part["summary"]["realized"], 3450)
        self.assertEqual(part["summary"]["unrealized"], 1750)
        self.assertEqual(part["summary"]["pnl"], 5200)
        end = run(bars, commands, slippage_bps=100, fee_bps=25)["summary"]
        self.assertEqual(end["unrealized"], 0)
        self.assertEqual(end["qty"], 0)
        self.assertEqual(end["realized"], 3450 + 21780 - 54 - 20250)
        self.assertEqual(end["cash"], SETTINGS["capital"] + end["realized"])

    def test_gap_does_not_consume_another_orders_cash(self):
        bars = [bar(), bar(1050)]
        out = run(bars, [order(qty=5), order(qty=5), order()], capital=10100)
        self.assertEqual([o["status"] for o in out["orders"]], ["CANCELLED", "FILLED", "REJECTED"])
        self.assertIn("cash", out["orders"][0]["reason"])
        self.assertEqual([f["order_id"] for f in out["fills"]], [2])
        self.assertEqual(out["summary"]["cash"], 4850)
        self.assertEqual(out["summary"]["available"], 4850)

    def test_insufficient_sell_reservations_and_invalid_cancels(self):
        bars = [bar(), bar(), bar()]
        commands = [order(1, 3, "SELL"), order(1, 3), order(2, 2, "SELL"), order(2, 2, "SELL"),
                    cancel(2, 3), order(2, 3, "SELL"), cancel(2, 3), cancel(2, 100)]
        out = run(bars, commands)
        self.assertEqual([o["status"] for o in out["orders"]],
                         ["REJECTED", "FILLED", "CANCELLED", "REJECTED", "FILLED"])
        self.assertEqual(sum("declined" in event["message"] for event in out["events"]), 2)
        self.assertEqual(out["summary"]["available_qty"], 0)

    def test_daily_lock_on_gap_persists_after_recovery_and_permits_exit(self):
        bars = [bar(), bar(), bar(800, 1200), bar(1200)]
        commands = [order(1, 50), order(2, 10), order(3), order(3, 50, "SELL")]
        out = run(bars, commands, loss_bps=100)
        self.assertTrue(out["summary"]["halted"])
        self.assertEqual(out["summary"]["realized"], 10000)
        self.assertEqual([o["status"] for o in out["orders"]],
                         ["FILLED", "CANCELLED", "REJECTED", "FILLED"])
        self.assertEqual(out["summary"]["reserved"], 0)

    def test_close_drawdown_peak_and_fee_induced_latch(self):
        bars = [bar(), bar(1000, 2000), bar(2000, 900)]
        out = run(bars, [order(qty=100)], loss_bps=100)
        self.assertEqual(out["summary"]["drawdown_pct"], 10)
        self.assertTrue(out["summary"]["halted"])
        out = run(bars, [order(qty=100), order()], fee_bps=100, loss_bps=10)
        self.assertTrue(out["summary"]["halted"])
        self.assertEqual(out["orders"][1]["status"], "CANCELLED")

    def test_expiration_releases_remainder_with_no_synthetic_sale(self):
        bars = [bar(volume=2), bar(close=1050)]
        out = run(bars, [order(qty=3), order(after=2)])
        self.assertEqual([o["status"] for o in out["orders"]], ["EXPIRED", "REJECTED"])
        self.assertEqual(out["summary"]["reserved"], 0)
        self.assertEqual(out["summary"]["available_qty"], 2)
        self.assertEqual(out["summary"]["equity"], 1000100)
        self.assertEqual(len(out["fills"]), 1)

    def test_reject_malformed_visible_commands_and_settings(self):
        bars = [bar(), bar()]
        for cmd in [order(qty=True), order(kind="LIMIT"), order(price=20), order(side="HOLD"),
                    order(kind="OTHER"), order(after=0), cancel(1, -1)]:
            with self.assertRaises(ValueError):
                run(bars, [cmd])
        for items in [[], bars * 38]:
            with self.assertRaises(ValueError):
                run(items, [])
        for values in [dict(cursor=0), dict(cursor=3), dict(loss_bps=0), dict(fee_bps=-1),
                       dict(slippage_bps=1.2), dict(latency=-1)]:
            with self.assertRaises(ValueError):
                run(bars, [], **values)
        with self.assertRaises(ValueError):
            run(bars, [order(2), order(1)])

    def test_all_prefixes_reconcile_and_inputs_never_change(self):
        rng = random.Random(31415)
        bars = [bar(rng.randint(900, 1100), rng.randint(900, 1100), rng.randint(0, 80))
                for _ in range(75)]
        commands = []
        for i in range(1, 75):
            side = rng.choice(["BUY", "SELL"])
            kind = rng.choice(["MARKET", "STOP", "LIMIT"])
            commands.append(order(i, rng.randint(1, 20), side, kind, None if kind == "MARKET" else 1000))
            if i % 4 == 0:
                commands.append(cancel(i, rng.randint(1, i)))
        original = deepcopy((bars, commands))
        params = dict(participation_bps=2350, fee_bps=8, slippage_bps=7)
        final = run(bars, commands, **params)
        for cursor in range(1, 76):
            out = run(bars, commands, cursor, **params)
            self.assertEqual(out["curve"], final["curve"][:cursor])
            self.assertEqual(out["fills"], [f for f in final["fills"] if f["bar"] <= cursor])
            cash, shares, volume = SETTINGS["capital"], 0, Counter()
            for fill in out["fills"]:
                sign = 1 if fill["side"] == "BUY" else -1
                shares += sign * fill["qty"]
                cash -= sign * fill["qty"] * fill["price"] + fill["fee"]
                volume[fill["bar"]] += fill["qty"]
                self.assertLessEqual(volume[fill["bar"]], bars[fill["bar"]-2]["volume"] * 2350 // 10000)
            summary = out["summary"]
            self.assertEqual((summary["cash"], summary["qty"]), (cash, shares))
            self.assertEqual(summary["equity"], cash + shares * bars[cursor-1]["close"])
            self.assertEqual(summary["pnl"], summary["realized"] + summary["unrealized"])
            self.assertGreaterEqual(summary["available_qty"], 0)
            self.assertGreaterEqual(summary["available"], 0)
            json.dumps(out, allow_nan=False)
        self.assertEqual(original, (bars, commands))
        self.assertEqual(final, run(bars, commands, **params))


if __name__ == "__main__":
    unittest.main()
