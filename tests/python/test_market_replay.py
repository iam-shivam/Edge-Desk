"""Integration checks for strategy timing, visible prefixes and stress attribution."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import unittest

from edgedesk.backtesting import market_replay as replay


CONFIG = dict(capital=1_000_000, fee_bps=0, slippage_bps=0, latency=0,
              participation_bps=10000, loss_bps=10000)
SHOCK = dict(bar=7, gap_pct=-20, volume_pct=0, extra_slippage=100, extra_latency=1)


def session():
    start = datetime.fromisoformat("2025-02-14T09:15:00+05:30")
    return [dict(time=(start + timedelta(minutes=5*i)).isoformat(), open=10000,
                 high=10000, low=10000, close=10000, volume=100)
            for i in range(75)]


def breakout():
    # First six closes flat. Break above the range, then close below its midpoint.
    bars = session()
    bars[6].update(high=10100, close=10100)
    bars[7].update(open=10100, high=10100, low=9800, close=9800)
    bars[8].update(open=9800, high=9800, low=9800, close=9800)
    return bars


def frame(bars, cursor, model="manual", commands=None, settings=CONFIG, stress=SHOCK):
    return replay.frame(bars, cursor, commands or [], settings, stress, model, 5)


def stresses(result):
    return {row["name"]: row for row in result["stress"]}


class MarketReplayTests(unittest.TestCase):
    def test_all_modes_are_prefix_causal_and_repeatable(self):
        original = breakout()
        config, shock = CONFIG.copy(), SHOCK.copy()
        for model in replay.MODELS:
            for cursor in (1, 6, 7, 8, 9, 15, 74):
                with self.subTest(model=model, cursor=cursor):
                    commands = [replay.order(1, "BUY", 2)] if model == "manual" else []
                    plan = commands.copy()
                    if model == "manual":
                        plan.append(replay.order(cursor+1, "SELL", 2))
                    bars = deepcopy(original)
                    for bar in bars[cursor:]:
                        bar.update(open=50400, close=70100, low=111, high=95000, volume=0)
                    saved = deepcopy((bars, plan))
                    before = frame(original, cursor, model, commands)
                    result = frame(bars, cursor, model, plan, config, shock)
                    self.assertEqual(result, before)
                    self.assertEqual(result["bars"], original[:cursor])
                    self.assertEqual(len(result["curve"]), cursor)
                    self.assertEqual(saved, (bars, plan))
                    self.assertEqual((config, shock), (CONFIG, SHOCK))
                    self.assertEqual(result, frame(bars, cursor, model, plan, config, shock))

    def test_comparisons_run_at_the_same_cursor_on_the_same_budget(self):
        bars = breakout()
        manual = frame(bars, 9)
        scores = {row["name"]: row for row in manual["comparison"]}
        self.assertEqual(set(scores), set(replay.MODELS.values()))
        self.assertEqual(scores["Manual"]["pnl"], 0)
        self.assertEqual(scores["Buy and hold"]["pnl"], -1000)
        self.assertEqual(scores["Opening range"]["pnl"], -1500)
        for model in ("hold", "trend", "breakout"):
            result = frame(bars, 9, model)
            self.assertEqual([row for row in manual["comparison"] if row["name"] != "Manual"],
                             result["comparison"])
            score = scores[replay.MODELS[model]]
            for field in ("pnl", "fees", "drawdown_pct", "qty", "halted"):
                self.assertEqual(score[field], result["summary"][field])
            self.assertEqual(score["fills"], len(result["fills"]))

    def test_fixed_intents_under_gap_liquidity_and_execution_shocks(self):
        bars = breakout()
        result = frame(bars, 9, "breakout")
        scenario = stresses(result)
        self.assertEqual(set(scenario), {"Baseline", "Price gap", "Liquidity", "Execution", "Combined"})
        self.assertEqual([(f["bar"], f["price"]) for f in result["fills"]], [(8, 10100), (9, 9800)])
        self.assertEqual(scenario["Baseline"]["pnl"], -1500)
        # A 20% gap before the signal would remove the breakout if signals were recomputed.
        self.assertEqual(scenario["Price gap"]["pnl"], 5 * (7840 - 8080))
        self.assertEqual(scenario["Price gap"]["impact"], 300)
        # The scheduled sale must be rejected if the entry could not fill by signal time.
        for name in ("Liquidity", "Combined"):
            self.assertEqual(scenario[name]["fills"], 0)
            self.assertEqual(scenario[name]["rejected"], 1)
        delayed = scenario["Execution"]
        self.assertEqual((delayed["qty"], delayed["rejected"]), (5, 1))
        self.assertEqual(delayed["pnl"], 5 * (9800 - 9898))
        for row in scenario.values():
            self.assertEqual(row["impact"], row["pnl"] - result["summary"]["pnl"])

    def test_price_step_and_volume_shock_have_different_clocks(self):
        bars = session()
        commands = [replay.order(1, "BUY", 2), replay.order(6, "BUY", 2), replay.order(7, "BUY", 2)]
        before = stresses(frame(bars, 6, commands=commands))
        for row in ("Price gap", "Liquidity"):
            self.assertEqual(before[row]["impact"], 0)
        at = stresses(frame(bars, 7, commands=commands))
        self.assertEqual(at["Price gap"]["pnl"], -4000)
        self.assertEqual(at["Liquidity"]["qty"], 4)  # bar 6 volume supplies bar 7
        after = stresses(frame(bars, 8, commands=commands))
        self.assertEqual(after["Liquidity"]["qty"], 4)
        self.assertEqual(after["Baseline"]["qty"], 6)
        self.assertEqual(after["Price gap"]["pnl"], -4000)

    def test_automatic_exit_cancels_remainder_and_sells_only_filled_shares(self):
        bars = breakout()
        bars[6]["volume"] = 2
        out = frame(bars, 9, "breakout")
        self.assertEqual([(o["status"], o["qty"], o["filled"]) for o in out["orders"]],
                         [("CANCELLED", 5, 2), ("FILLED", 2, 2)])
        self.assertEqual(out["summary"]["qty"], 0)
        delayed = frame(bars, 9, "breakout", settings=CONFIG | {"latency": 3})
        self.assertEqual(len(delayed["orders"]), 1)
        self.assertEqual(delayed["orders"][0]["status"], "CANCELLED")
        self.assertFalse(delayed["fills"])

    def test_trend_needs_nine_closes_and_exits_once(self):
        bars = session()
        bars[8].update(high=10300, close=10300)
        bars[9].update(open=10300, high=10300, low=9700, close=9700)
        self.assertEqual(frame(bars, 8, "trend")["orders"], [])
        signal = frame(bars, 9, "trend")
        self.assertEqual(signal["orders"][0]["after"], 9)
        self.assertEqual(signal["fills"], [])
        out = frame(bars, 75, "trend")
        self.assertEqual([(f["side"], f["bar"]) for f in out["fills"]], [("BUY", 10), ("SELL", 11)])

    def test_rejected_commands_count_in_comparisons_without_negative_cash(self):
        cmds = [replay.order(1, "SELL", 2), replay.order(1, "BUY", 101), replay.order(1, "BUY", 1)]
        out = frame(session(), 2, commands=cmds)
        self.assertEqual([o["id"] for o in out["orders"]], [1, 2, 3])
        self.assertEqual([o["status"] for o in out["orders"]], ["REJECTED", "REJECTED", "FILLED"])
        self.assertEqual(out["comparison"][0]["rejected"], 2)
        self.assertEqual(stresses(out)["Baseline"]["rejected"], 2)
        self.assertEqual(out["summary"]["cash"], 990000)
        with self.assertRaises(ValueError):
            frame(session(), 2, "trend", cmds)
        with self.assertRaises(ValueError):
            frame(session(), 2, commands=[replay.order(2, "BUY", 1), cmds[0]])
        with self.assertRaises(ValueError):
            frame(session()[:-1], 5)
        with self.assertRaises(ValueError):
            frame(session(), 2, "unknown")

    def test_offline_fixture_is_complete_and_matches_independent_runs(self):
        data = replay.example()
        json.dumps(data, allow_nan=False)
        self.assertEqual((data["symbol"], data["source"]), ("RELIANCE", "demo"))
        self.assertEqual(len(data["bars"]), 75)
        self.assertEqual(len(data["frames"]), 75)
        for i, item in enumerate(data["frames"], 1):
            self.assertEqual(item["cursor"], i)
            self.assertEqual(item["point"]["equity"], item["summary"]["equity"])
            self.assertNotIn("bars", item)
            self.assertNotIn("curve", item)
            self.assertEqual(len(item["comparison"]), 4)
            self.assertEqual(len(item["stress"]), 5)
        cmds = [replay.order(4, "BUY", 20), replay.order(21, "SELL", 8), replay.order(49, "SELL", 12)]
        for i in (1, 4, 5, 21, 22, 50, 75):
            expected = replay.frame(data["bars"], i, cmds, data["settings"], data["stress"], "manual", 10)
            row = data["frames"][i-1]
            for key in ("summary", "fills", "orders", "events", "comparison", "stress"):
                self.assertEqual(row[key], expected[key])
            self.assertEqual([f["point"] for f in data["frames"][:i]], expected["curve"])


if __name__ == "__main__":
    unittest.main()
