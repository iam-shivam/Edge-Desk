"""Offline checks for the two official NSE MCP adapters."""
import io
import json
import tempfile
import threading
import http.client
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch
from edgedesk.market import nse_mcp as m
from edgedesk.web import terminal

def bar(d, series='EQ'):
    return dict(date=d,symbol='INFY',series=series,open=11,low=10,high=12,close=11,volume=100)

class NSETests(unittest.TestCase):
    def test_pages_dates_and_actions(self):
        client=Mock()
        client.call.side_effect=[
            dict(symbol='INFY',data=[bar('2026-10-02'),bar('2026-10-01','T0')],next_end_date='2026-09-30'),
            dict(symbol='INFY',data=[bar('2026-08-10'),bar('2026-08-10')],from_date='2026-06-23'),
            dict(symbol='INFY',actions=[dict(exDate='2026-08-10',actionType='BONUS',purpose='Bonus 1:1')])]
        with patch.object(m,'now',return_value=m.DT(2026,12,23,tzinfo=m.IST)):
            report=m.history(client,'INFY',6)
        self.assertEqual(client.call.call_args_list[1].kwargs['endDate'],'2026-09-30')
        self.assertEqual(report['excluded'],['2026-10-01'])
        self.assertEqual([r[0] for r in report['bars']],['2026-08-10','2026-10-02'])
        self.assertEqual(report['actions'][0]['type'],'BONUS')
        self.assertFalse(report['errors'])

    def test_stalled_cursor(self):
        client=Mock()
        client.call.side_effect=[dict(symbol='INFY',data=[],next_end_date='2099-01-01'),m.FeedError()]
        self.assertTrue(m.history(client,'INFY',3)['errors'])
        self.assertEqual(client.call.call_count,2)

    def test_cache_slice(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m,'CACHE',Path(tmp)/'x.sqlite'), \
            patch.object(m,'Client'),patch.object(m,'history') as fn:
            h=m.empty('INFY',60)
            h.update(bars=[[h['start'],10,11,9,10,100],[h['end'],10,11,9,10,100]])
            fn.return_value=h
            self.assertEqual(len(m.research('INFY',60)['bars']),2)
            self.assertEqual(len(m.research('INFY',1)['bars']),1)
            fn.assert_called_once()

    def test_mover_time_and_units(self):
        client=Mock()
        client.call.return_value=dict(index='loosers',data=dict(allSec=dict(timestamp='23-Dec-2026 16:00:00',data=[
            dict(symbol='EXAMPLE',series='EQ',ltp=50,perChange=-3,trade_quantity='2.4 L'),
            dict(symbol='OTHER',series='EQ',ltp=65,perChange=2,trade_quantity='12 K')])))
        ts,rows=m.mover_side(client,'loosers')
        self.assertEqual(ts,'2026-12-23T16:00:00+05:30')
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['volume'],240000)

    def test_rpc_json_and_sse(self):
        for kind,data in [('application/json',b'{"id":7}'),('text/event-stream',b'data: {"id":6}\n\ndata: {"id":7}\n\n')]:
            buf=io.BytesIO(data)
            buf.headers=Message()
            buf.headers['Content-Type']=kind
            self.assertEqual(m.read_message(buf,7)['id'],7)

    def test_allowlist(self):
        for sym,months in [('ABC/DEF',12),('INFY',72),('',1),('http://foo',3)]:
            with self.assertRaises(ValueError): m.validate(sym,months)
        m.validate('M&M',12)
        with self.assertRaises(ValueError): m.Client('market').call('arbitrary_tool')
        self.assertEqual(m.shift(m.date(2024,3,31),1),m.date(2024,2,29))

    def test_local_route(self):
        with terminal.ThreadingHTTPServer(('127.0.0.1',0),terminal.Handler) as srv, \
             patch.object(m,'research',return_value={'symbol':'M&M'}) as fetch:
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            try:
                for sym,code in [('M%26M',200),('AB%2FCD',400),('ABC&extra=7',400)]:
                    c=http.client.HTTPConnection(*srv.server_address,timeout=5)
                    c.request('GET','/api/nse?months=3&symbol='+sym)
                    r=c.getresponse()
                    self.assertEqual(r.status,code)
                    if code==200:self.assertEqual(json.loads(r.read())['symbol'],'M&M')
                    c.close()
                fetch.assert_called_once_with('M&M',3)
            finally:srv.shutdown()
