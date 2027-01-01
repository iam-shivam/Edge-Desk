"""Randomized invariants run in the optional backend test environment."""
import unittest
try:
    from hypothesis import given, settings, strategies as st
except ImportError as exc:
    raise unittest.SkipTest("Install requirements-test.txt for property tests") from exc

from tests.python.test_accounting import entries
from edgedesk.settlement import accounting as model
from edgedesk.settlement.clearing import OPENING, add


class FinancialProperties(unittest.TestCase):
    @settings(max_examples=100, derandomize=True, database=None, deadline=None)
    @given(lots=st.integers(1,40), old=st.integers(8100,12000), new=st.integers(8000,12200),
           partial=st.integers(10,100), sold=st.integers(0,9))
    def test_restatement_conserves_cash_and_units_across_partial_delivery(self,lots,old,new,partial,sold):
        qty = lots*20
        facts = entries(qty, old, new, sold, partial)
        result = model.compare(facts,"2026-12-21",len(facts)-1)
        final, prior = result["revised"], result["original"]
        self.assertEqual(final["settled"],model.check_deliveries(facts))
        self.assertEqual(prior["settled"],final["settled"])
        self.assertEqual(result["delta"]["cash"],qty*(old-new))
        self.assertEqual(result["delta"]["equity"],qty*(old-new))
        self.assertEqual(result["delta"]["market"],0)
        for r, price in ((prior,old),(final,new)):
            cash = sold*10100-qty*price
            self.assertEqual(add(r["settled"],r["outstanding"]),dict(INR=cash,INFY=qty-sold))
            self.assertEqual(r["totals"]["equity"],OPENING+cash+10000*(qty-sold))
            self.assertEqual(r["totals"]["realized"],sold*(10100-price))
            self.assertEqual(r["totals"]["cost"],(qty-sold)*price)
        self.assertEqual(model.as_of(facts[:-1], "2026-12-21",len(facts)-1),prior)
