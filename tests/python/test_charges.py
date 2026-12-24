"""Paper charge schedules, integer rounding and partial execution invariants."""
from copy import deepcopy
from random import Random
import unittest

from edgedesk.settlement import charges


def fill(key="1", order=1, side="BUY", qty=100, price=10_000, symbol="TEST"):
    return dict(id=key, order_id=order, trade_date="2026-04-02", symbol=symbol,
                side=side, qty=qty, price=price, amount=qty * price)


class ChargeTests(unittest.TestCase):
    def setUp(self):
        self.delivery = charges.presets()["delivery"]
        self.intraday = charges.presets()["intraday"]

    def test_delivery_purchase_and_sale_on_separate_days(self):
        buy = charges.calculate([fill()], self.delivery)["totals"]
        self.assertEqual(buy, dict(brokerage=0, exchange=31, sebi=1, gst=6, stamp=150,
                                   stt=1000, total=1188, turnover=1_000_000, net_cash=-1_001_188))
        sale = dict(fill(side="SELL"), trade_date="2026-04-06")
        sell = charges.calculate([sale], self.delivery)["totals"]
        self.assertEqual(sell, dict(buy, stamp=0, total=1038, net_cash=998_962))

    def test_intraday_round_trip_with_separate_brokerage_caps(self):
        trades = [fill(qty=1000), fill("2", 2, "SELL", 1000)]
        report = charges.calculate(trades, self.intraday)
        buy, sell = report["lines"]
        self.assertEqual((buy["brokerage"], sell["brokerage"]), (2000, 2000))
        self.assertEqual((buy["stt"], sell["stt"]), (0, 2500))
        self.assertEqual((buy["stamp"], sell["stamp"]), (300, 0))
        self.assertEqual(report["totals"], dict(brokerage=4000, exchange=614, sebi=20,
                         gst=834, stamp=300, stt=2500, turnover=20_000_000, total=8268, net_cash=-8268))

    def test_order_cap_across_partial_fills_and_uncapped_override(self):
        fills = [fill("first", qty=600), fill("second", qty=400)]
        capped = charges.calculate(fills, self.intraday)
        self.assertEqual([line["brokerage"] for line in capped["lines"]], [1200, 800])
        self.assertEqual(capped["totals"], charges.calculate([fill(qty=1000)], self.intraday)["totals"])
        uncapped = dict(self.intraday, brokerage_cap_paise=0)
        self.assertEqual(charges.calculate(fills, uncapped)["totals"]["brokerage"], 3000)
        separate = [fills[0], dict(fills[1], order_id=2)]
        self.assertEqual(charges.calculate(separate, self.intraday)["totals"]["brokerage"], 3000)

    def test_stt_rounding_once_for_the_day(self):
        trades = [fill("a", qty=1, price=25_000), fill("b", 2, qty=1, price=25_000, symbol="ABC")]
        lines = charges.calculate(trades, self.delivery)["lines"]
        self.assertEqual([x["stt"] for x in lines], [50, 50])
        for price, expected in [(49_000, 0), (50_000, 100), (150_000, 200)]:
            result = charges.calculate([fill(qty=1, price=price)], self.delivery)
            self.assertEqual(result["totals"]["stt"], expected)

    def test_explicit_rates_gst_basis_and_tie_by_fill_id(self):
        custom = dict.fromkeys(charges.labels(), 0)
        custom.update(brokerage_ppm=5000, gst_ppm=500_000, stt_buy_ppm=100_000,
                      stamp_buy_ppm=250_000)
        trades = [fill("b", qty=1, price=50), fill("a", qty=1, price=50)]
        report = charges.calculate(trades, custom)
        self.assertEqual([x["brokerage"] for x in report["lines"]], [0, 1])
        self.assertEqual(report["totals"]["gst"], 1)
        self.assertEqual(report["totals"]["stamp"], 25)
        reverse = charges.calculate(reversed(trades), custom)
        self.assertEqual(reverse["lines"], report["lines"][::-1])

    def test_zero_schedule_empty_input_and_sub_ppm_exchange_rate(self):
        empty = charges.calculate([], self.delivery)
        self.assertEqual(empty["lines"], [])
        self.assertTrue(all(x == 0 for x in empty["totals"].values()))
        free = dict.fromkeys(charges.labels(), 0)
        trade = fill(qty=10_000, price=100_000)
        self.assertEqual(charges.calculate([trade], free)["totals"]["total"], 0)
        fee = charges.calculate([trade], dict(free, exchange_ppb=1))
        self.assertEqual(fee["totals"]["total"], 1)

    def test_validation_and_independent_presets(self):
        settings = charges.validate(self.delivery)
        self.assertEqual(settings.keys(), charges.labels().keys())
        settings["gst_ppm"] = 0
        self.assertEqual(charges.presets()["delivery"]["gst_ppm"], 180_000)
        self.assertEqual(self.delivery["gst_ppm"], 180_000)
        for invalid in [None, {}, dict(self.delivery, extra=1),
                        dict(self.delivery, brokerage_cap_paise=-1),
                        dict(self.delivery, brokerage_cap_paise=100_000_001),
                        dict(self.delivery, stt_sell_ppm=1_000_001),
                        dict(self.delivery, exchange_ppb=1_000_000_001),
                        dict(self.delivery, gst_ppm=False), dict(self.delivery, sebi_ppm=1.0),
                        dict(self.delivery, brokerage_ppm="300")]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                charges.calculate([], invalid)

    def test_reject_inconsistent_fills(self):
        for invalid in [None, {}, fill(), fill("2", side="SELL"), fill("2", symbol="OTHER"),
                        dict(fill("2"), order_id=True), dict(fill("2"), side="buy"),
                        dict(fill("2"), trade_date="2026-04-03"), fill("2", qty=0),
                        fill("2", price=True), dict(fill("2"), amount=999_999)]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                charges.calculate([fill(), invalid], self.delivery)

    def test_random_partial_fills_match_single_execution_and_conserve_money(self):
        random = Random(111)
        for rates in (self.intraday, self.delivery):
            trades, whole = [], []
            for order in range(1, 75):
                price = random.randint(1, 3_000_000)
                side = random.choice(["BUY", "SELL"])
                sizes = [random.randint(1, 30) for _ in range(random.randint(1, 8))]
                whole.append(fill(str(order), order, side, sum(sizes), price))
                trades.extend(fill(f"{order}-{i}", order, side, qty, price) for i, qty in enumerate(sizes))
            before = deepcopy(trades)
            report = charges.calculate(trades, rates)
            self.assertEqual(before, trades)
            self.assertEqual(report["totals"], charges.calculate(whole, rates)["totals"])
            for line, trade in zip(report["lines"], trades, strict=True):
                self.assertEqual(line["id"], trade["id"])
                self.assertEqual(line["total"], sum(line[k] for k in charges.COMPONENTS))
                gross = trade["amount"] * (1 if trade["side"] == "SELL" else -1)
                self.assertEqual(line["net_cash"] + line["total"], gross)
            for key, amount in report["totals"].items():
                self.assertEqual(amount, sum(line[key] for line in report["lines"]))
