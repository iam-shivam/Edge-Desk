"""Offline tests for the public context adapters."""
import json
import unittest
from unittest.mock import patch

from edgedesk.market import context_feed as c


class ContextTest(unittest.TestCase):
    @patch.object(c, '_read')
    def test_quote(self, read):
        meta = dict(symbol='DX-Y.NYB', regularMarketTime=1664217200, chartPreviousClose=85,
                    regularMarketChangePercent=0.3, regularMarketPrice=101.5)
        read.return_value = json.dumps({'chart': {'result': [{'meta': meta}]}})
        q = c._quote('DXY')
        self.assertEqual(q['change'], 0.3)
        self.assertTrue(q['stamp'].endswith('+05:30'))
        with self.assertRaises(ValueError):
            c._quote('USDINR')
        del meta['regularMarketChangePercent']
        read.return_value = json.dumps({'chart': {'result': [{'meta': meta}]}})
        self.assertIsNone(c._quote('DXY')['change'])

    @patch.object(c, '_read')
    def test_futures(self, read):
        contract = dict(SYMBOL='NIFTY', INSTRUMENTTYPE='FUTIDX', EXPIRYDATE='29-Dec-2026',
                        LASTPRICE='25,265.25', PERCHANGE='-0.23', TIMESTMP='23-Dec-2026 13:17')
        read.return_value = json.dumps(dict(giftnifty=contract))
        q = c._quote('GIFT Nifty')
        self.assertEqual(q['price'], 25265.25)
        self.assertEqual(q['expiry'], '29-Dec-2026')
        self.assertEqual(q['stamp'], '2026-12-23T13:17:00+05:30')

    @patch.object(c, '_read')
    def test_headlines(self, read):
        read.return_value = b"""<rss><channel>
            <item><title>Skip</title><link>javascript:foo()</link></item>
            <item><title>Acme &amp; Co</title>
              <link>https://nsearchives.nseindia.in/corporate/a.pdf</link>
              <description>foo|SUBJECT: Board meeting</description>
              <pubDate>23-Dec-2026 17:35:23</pubDate></item>
            </channel></rss>"""
        rows = c._rss('Announcements')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['title'], 'Acme & Co · Board meeting')
        self.assertEqual(c._date('Wed, 23 Dec 2026 15:40:00').hour, 15)
        self.assertEqual(c._date('Mon, 21 Dec 2026 21:00:00 GMT').day, 22)
        self.assertFalse(c._link('https://nseindia.in.evil.example/a.pdf', 'NSE'))
        self.assertFalse(c._link('https://evil.example@rbi.org.in/a.pdf', 'RBI'))
        read.return_value = b'<!DOCTYPE rss><rss/>'
        with self.assertRaises(ValueError):
            c._rss('Earnings')

    @patch.object(c, '_read', side_effect=TimeoutError)
    def test_outage(self, read):
        demo = c.demo()
        read.assert_not_called()
        scan = c.collect()
        self.assertEqual(len(scan['markets']), len(demo['markets']))
        self.assertTrue(all(row['price'] is None for row in scan['markets']))
        self.assertEqual(scan['news'], [])
        self.assertEqual(len(scan['errors']), len(scan['markets']) + len(c.NEWS))
        json.dumps(scan, allow_nan=False)
        with self.assertRaises(ValueError):
            c._num('NaN')


if __name__ == '__main__':
    unittest.main()
