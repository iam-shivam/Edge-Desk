"""Regression tests for timing, costs and signal stability on fixed inputs."""
import contextlib
import io
import math
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from edgedesk.analytics import experiments as e
from edgedesk.web import terminal
from edgedesk.market.research import IST, cli


def series(n):
    start=datetime(2020,1,1,15,30,tzinfo=IST)
    out=[]
    for i in range(n):
        price=110 + 9*math.sin(i/15) + math.cos(i/2)
        out.append([start+i*timedelta(days=1),price+.25,price+1,price-1,price,1000])
    return out


class ExperimentsTest(unittest.TestCase):
    def test_no_future_input_changes_flags(self):
        closes=[r[4] for r in series(205)]
        functions=[e.sma_flags,e.momentum_flags,e.reversion_flags]
        functions.extend((lambda xs,f=f,s=s:e.sma_flags(xs,f,s)) for f in e.FAST for s in e.SLOW)
        for fn in functions:
            full=fn(closes)
            for end in (1,19,20,21,49,50,63,64,93,150,170,194):
                self.assertEqual(fn(closes[:end]),full[:end])

    def test_short_history(self):
        self.assertEqual(e.compare(series(401))['windows'],{})
        self.assertFalse(any(e.sma_flags(list(range(49)))))
        self.assertTrue(e.sma_flags(list(range(50)))[-1])
        with self.assertRaises(ValueError): e.sma_flags([1],50,50)

    def test_next_open_and_gaps(self):
        rows=series(4)
        rows[1][1]=120
        rows[2][1]=90
        result=e.run(rows,[True,False,False,True],1,0)
        self.assertEqual(result['net'],-25.0)
        self.assertEqual(result['trades'][0][2:4],[120,90])
        self.assertEqual(result['count'],1)
        self.assertEqual(result['trades'][0][-1],'Open')

    def test_liquidation_and_fee(self):
        rows=series(3)
        result=e.run(rows,[True,True,True],1,20)
        self.assertEqual(result['count'],1)
        self.assertEqual(result['trades'][0][-1],'Final close')
        self.assertEqual(result['net'],round(100*(rows[-1][4]*.999/(rows[1][1]*1.001)-1),2))
        self.assertEqual(result['exposure'],100)

    def test_no_trade(self):
        m=e.run(series(10),[False]*10,1,10)
        self.assertIsNone(m['win'])
        self.assertEqual(m['net'],0)
        self.assertEqual(m['dd'],0)

    def test_comparable_dates(self):
        c=e.compare(series(940))
        for size in ('252','756'):
            w=c['windows'][size]
            self.assertEqual(w['models']['SMA 20 / 50']['net'],w['grid'][1][0])
            for model in w['models'].values():
                self.assertEqual(len(model['curve']),int(size))
                self.assertLessEqual(model['stress'],model['net'])
                self.assertGreaterEqual(model['dd'],0)

    def test_openalgo_is_optional_and_key_isolated(self):
        with patch.dict(os.environ,{'EDGE_OPENALGO_KEY':'offline-test'}):
            self.assertEqual(terminal.parse([]).port,8765)
            self.assertEqual(terminal.parse(['--openalgo']).port,8766)
            for flags in (['--source','demo'],['--snapshot']):
                with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                    terminal.parse(['--openalgo',*flags])
            with patch('edgedesk.market.research.subprocess.check_output',return_value=b'{}') as check:
                cli('market','quote','NSE:INFY')
                self.assertNotIn('EDGE_OPENALGO_KEY',check.call_args.kwargs['env'])
