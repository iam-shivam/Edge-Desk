"""Regression tests for point-in-time selection and resumable research."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from edgedesk.backtesting import market_replay
from edgedesk.backtesting import replay_data
from edgedesk.backtesting import walkforward as wf


def snapshot(symbols=("INFY",), train=2, test=2, size=8, models=("hold", "breakout", "trend")):
    sessions = {s: dict(list(replay_data.demo(s).items())[:size]) for s in symbols}
    return dict(version=wf.VERSION, sessions=sessions,
                config=dict(symbols=list(symbols), train=train, test=test, quantity=10,
                            settings=market_replay.DEFAULTS.copy(), models=list(models), source="demo"))


def tape(rows, level=10_000, after=0):
    for b in rows[after:]:
        b.update(open=level, high=level, low=level, close=level, volume=100_000)


class WalkForwardTests(unittest.TestCase):
    def test_frozen_snapshot_four_folds_and_trade_reconciliation(self):
        payload = snapshot(("INFY", "RELIANCE"), 10, 5, 30)
        frozen = deepcopy(payload)
        report = wf.calculate(payload)
        self.assertEqual(payload, frozen)
        self.assertEqual(report["total_folds"], 4)
        self.assertEqual(report["unused_days"], 0)
        self.assertEqual(report["common_days"], 30)
        self.assertEqual(report["summary"]["test_days"], 20)
        calendar = sorted(payload["sessions"]["INFY"])
        self.assertEqual([d["day"] for d in report["days"]], calendar[10:])
        for i, f in enumerate(report["folds"]):
            self.assertEqual(f["index"], i + 1)
            self.assertEqual((f["train_start"], f["train_end"], f["test_start"], f["test_end"]),
                             tuple(calendar[i*5 + n] for n in (0, 9, 10, 14)))
            self.assertEqual(len(f["choices"]), 2)
            for c in f["choices"]:
                self.assertEqual(len(c["scores"]), 7)
                self.assertEqual(c["train_pnl"], max(s["pnl"] for s in c["scores"]))
        self.assertEqual(report["summary"]["capital"], 20_000_000)
        for key in wf.TOTALS:
            self.assertEqual(report["summary"][key], sum(f[key] for f in report["folds"]))
            self.assertEqual(report["summary"][key], sum(d[key] for d in report["days"]))
        for d in report["days"]:
            self.assertEqual(d["pnl"], sum(leg["pnl"] for leg in d["legs"]))
            for leg in d["legs"]:
                cash = shares = 0
                for fill in leg["executions"]:
                    self.assertEqual(fill["time"][:10], d["day"])
                    qty = fill["qty"] if fill["side"] == "BUY" else -fill["qty"]
                    shares += qty
                    cash -= qty * fill["price"] + fill["fee"]
                    self.assertGreaterEqual(shares, 0)
                self.assertEqual(leg["residual_qty"], shares)
                self.assertEqual(leg["pnl"], cash + shares * leg["close"])

    def test_selection_is_per_symbol_and_frozen_during_test(self):
        p = snapshot(("INFY", "RELIANCE"), 1, 1, 3)
        p["config"]["settings"].update(fee_bps=0, slippage_bps=0)
        for s, change in (("INFY", 2000), ("RELIANCE", -2000)):
            for i, rows in enumerate(p["sessions"][s].values()):
                tape(rows)
                tape(rows, 10_000 + change * (-1 if i == 1 else 1), 2)
        r = wf.calculate(p)
        self.assertEqual([[c["label"] for c in f["choices"]] for f in r["folds"]],
                         [["Day hold", "Range 3"], ["Range 3", "Day hold"]])
        self.assertEqual([d["pnl"] for d in r["days"]], [-20000, -20000])
        self.assertEqual([d["benchmark"] for d in r["days"]], [0, 0])
        self.assertEqual(r["summary"]["drawdown_pct"], 0.2)

    def test_future_test_prices_cannot_select_their_own_candidate(self):
        p = snapshot()
        first = wf.calculate(p)
        dates = sorted(p["sessions"]["INFY"])
        for day in dates[4:]:
            tape(p["sessions"]["INFY"][day])
            tape(p["sessions"]["INFY"][day], 700_000, 3)
        altered = wf.calculate(p)
        self.assertEqual(first["folds"][0], altered["folds"][0])
        self.assertEqual(first["days"][:2], altered["days"][:2])
        self.assertEqual(first["folds"][1]["choices"], altered["folds"][1]["choices"])
        self.assertNotEqual(first["folds"][1]["benchmark"], altered["folds"][1]["benchmark"])

    def test_calendar_intersection_and_skipped_tail(self):
        p = snapshot(("RELIANCE", "INFY"), train=3, test=2, size=10)
        dates = sorted(p["sessions"]["INFY"])
        del p["sessions"]["INFY"][dates[1]]
        del p["sessions"]["RELIANCE"][dates[6]]
        r = wf.calculate(p)
        self.assertEqual((r["common_days"], r["total_folds"], r["unused_days"]), (8, 2, 1))
        self.assertEqual([d["day"] for d in r["days"]], [dates[i] for i in (4, 5, 7, 8)])

    def test_latency_costs_exit_and_like_for_like_comparator(self):
        p = snapshot(models=("hold",))
        p["config"]["settings"].update(fee_bps=10, slippage_bps=100, latency=2)
        for rows in p["sessions"]["INFY"].values():
            tape(rows)
        r = wf.calculate(p)
        for d in r["days"]:
            self.assertEqual(d["benchmark"], d["pnl"])
            self.assertEqual((d["trades"], d["fills"], d["residual_qty"]), (1, 2, 0))
            self.assertEqual((d["pnl"], d["fees"], d["slippage"]), (-2200, 200, 2000))
            self.assertEqual([(e["bar"], e["price"]) for e in d["legs"][0]["executions"]],
                             [(4, 10100), (71, 9900)])
        self.assertEqual(r["summary"]["excess"], 0)
        self.assertEqual(r["summary"]["drawdown_pct"], 0.132)

    def test_unfilled_exit_is_marked_and_never_booked_as_a_sale(self):
        p = snapshot(models=("hold",))
        p["config"]["settings"].update(fee_bps=0, slippage_bps=0)
        for rows in p["sessions"]["INFY"].values():
            tape(rows)
            rows[-1].update(high=11_000, close=11_000)
            for b in rows[69:]:
                b["volume"] = 0
        r = wf.calculate(p)
        for d in r["days"]:
            self.assertEqual((d["pnl"], d["residual_qty"], d["fills"]), (10_000, 10, 1))
            self.assertEqual(d["legs"][0]["executions"][0]["side"], "BUY")
        self.assertEqual(r["summary"]["residual_qty"], 60)

    def test_signals_use_confirmed_closes_and_execute_later(self):
        p = snapshot(models=("breakout",))
        p["config"]["settings"].update(fee_bps=0, slippage_bps=0)
        for rows in p["sessions"]["INFY"].values():
            tape(rows)
            rows[3].update(close=11_000, high=11_000)
            rows[4].update(open=10_500, high=10_500, low=9_900, close=9_900)
        leg = wf.calculate(p)["days"][0]["legs"][0]
        self.assertEqual(leg["label"], "Range 6")
        self.assertEqual(leg["trades"], 0)
        # With only the test day's reversal, the training tie still selects Range 3.
        for rows in list(p["sessions"]["INFY"].values())[:2]:
            tape(rows)
        leg = wf.calculate(p)["days"][0]["legs"][0]
        self.assertEqual(leg["label"], "Range 3")
        self.assertEqual([f["bar"] for f in leg["executions"]], [5, 6])
        self.assertEqual(leg["pnl"], -5000)

    def test_checkpoint_after_interrupt_and_final_callback(self):
        p = snapshot()
        saved = []

        def cancel(result):
            saved.append(json.loads(json.dumps(result)))
            if len(saved) == 2:
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            wf.calculate(p, progress=cancel)
        self.assertEqual([len(r["folds"]) for r in saved], [1, 2])
        restored = wf.calculate(p, checkpoint=saved[-1], progress=saved.append)
        self.assertEqual(len(saved), 3)
        self.assertEqual(restored, wf.calculate(p))
        self.assertEqual(restored, saved[-1])
        with patch.object(wf, "_run", side_effect=AssertionError("Unexpected replay")):
            self.assertEqual(restored, wf.calculate(p, checkpoint=restored, progress=self.fail))
        saved[0]["days"][0]["fees"] += 1
        with self.assertRaises(ValueError):
            wf.calculate(p, checkpoint=saved[0])
        p["config"]["quantity"] += 1
        with self.assertRaises(ValueError):
            wf.calculate(p, checkpoint=restored)

    def test_invalid_or_incomplete_input_fails_closed(self):
        for override in (dict(train=0), dict(train=7), dict(test=True), dict(quantity=0),
                         dict(symbols=["INFY", "INFY"]), dict(models=["manual"]), dict(models=[])):
            with self.subTest(override=override), self.assertRaises(ValueError):
                p = snapshot()
                p["config"].update(override)
                wf.calculate(p)
        p = snapshot()
        next(iter(p["sessions"]["INFY"].values())).pop()
        with self.assertRaises(ValueError):
            wf.calculate(p)
        with self.assertRaises(ValueError):
            wf.calculate(dict(snapshot(), version=2))


if __name__ == "__main__":
    unittest.main()
