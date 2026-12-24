"""Offline service contract, controls and notification transport tests."""
import json, sqlite3, unittest, threading, http.client, os, io, contextlib
from unittest.mock import patch
from urllib.parse import parse_qs
from edgedesk.market.research import IST, DT, TD
from edgedesk.analytics import desk, engine
from edgedesk.web import terminal
from edgedesk.market import feeds

class ServiceTests(unittest.TestCase):
    def test_http_whitelist(self):
        with terminal.ThreadingHTTPServer(('127.0.0.1',0),terminal.Handler) as srv:
            th=threading.Thread(target=srv.serve_forever,daemon=True)
            th.start()
            try:
                for path,expected in [('/',200),('/app.js',200),('/quant.js',200),('/style.css',200),('/api/state',200),
                    ('/api/health',200),('/trading.js',200),('/trading.css',200),
                    ('/local/private.xml',404),('/../journal.csv',404)]:
                    c=http.client.HTTPConnection(*srv.server_address,timeout=4)
                    c.request('GET',path)
                    r=c.getresponse()
                    self.assertEqual(r.status,expected)
                    if path=='/api/state': self.assertIn('heartbeat',json.loads(r.read()))
                    c.close()
                c=http.client.HTTPConnection(*srv.server_address,timeout=4)
                c.request('GET','/api/state',headers={'Host':'other.invalid'})
                self.assertEqual(c.getresponse().status,403)
                c.close()
            finally: srv.shutdown()
    def test_notify_gate(self):
        for args in (['--source','public'],['--source','demo'],['--source','monetry'],['--source','kite','--snapshot'],['--source','kite']):
            with patch.dict(os.environ,clear=True),contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                terminal.parse(args+['--notify','telegram'])
    def test_no_real_sends(self):
        env={'TG_TOKEN':'fake','TG_CHAT':'42','WA_FROM':'+100','WA_TO':'+200','TW_SID':'ACfake','TW_TOKEN':'dummy','WA_TEMPLATE':'HXfake'}
        with patch.dict(os.environ,env),patch('edgedesk.analytics.desk.request',side_effect=[{'ok':True},{'sid':'SM'}]) as req:
            desk.send('telegram','example')
            desk.send('whatsapp','example')
            self.assertEqual(parse_qs(req.call_args_list[0].args[1].decode())['chat_id'],['42'])
            self.assertEqual(json.loads(parse_qs(req.call_args_list[1].args[1].decode())['ContentVariables'][0]),{'1':'example'})
    def test_duplicate_and_stale(self):
        t=DT(2026,12,23,12,0,tzinfo=IST)
        db=sqlite3.connect(':memory:')
        db.execute('create table events(id text primary key,status text)')
        d=dict(passed=True,stamp=t.isoformat(),hi=105,lo=99,series=[['',0,0,0,106]],rv=1.7,label='Up breakout',side=1)
        with patch('edgedesk.analytics.desk.send') as send,patch('edgedesk.analytics.desk.now',return_value=t):
            for ch in ('telegram','whatsapp')*2: desk.alert(db,'INFY',d,ch)
            d['stamp']=(t-TD(minutes=5)).isoformat()
            desk.alert(db,'TCS',d,'telegram')
            self.assertEqual(send.call_count,2)
        db.close()
    def test_kite_contract(self):
        row=dict(instrument_token=408065,last_price=209,ohlc=dict(close=200),timestamp='2026-12-23 12:00:00')
        with patch('edgedesk.market.feeds.cli',return_value={'NSE:INFY':row}) as cli:
            d=feeds.kite_quotes()
            self.assertAlmostEqual(d['INFY']['change'],4.5)
            self.assertEqual(cli.call_args.args[:2],('market','quote'))
            self.assertTrue(d['INFY']['stamp'].endswith('+05:30'))
    def test_daily_adjustment(self):
        row=dict(meta=dict(symbol='INFY.NS'),timestamp=[1600000000],
            indicators=dict(quote=[dict(open=[10],high=[12],low=[8],close=[10],volume=[100])],adjclose=[dict(adjclose=[5])]))
        with patch('edgedesk.market.feeds.request',return_value=dict(chart=dict(result=[row]))):
            self.assertEqual(feeds.public_history('INFY')[0][1:],[5,6,4,5,100])
    def test_angel_stream(self):
        line=b'data: {"INFY":[110,100,112,99,100,4000,1798020570]}\n\n'
        out={}
        with patch('edgedesk.market.feeds.urlopen',return_value=io.BytesIO(line)): feeds.ticks(out.update)
        self.assertEqual(out['INFY']['source'],'Angel One')
        self.assertAlmostEqual(out['INFY']['change'],10)
    def test_correlations(self):
        a={k:k for k in range(40)}
        self.assertEqual(engine.correlate(dict(a=a,b={k:-k for k in a}))['a']['b'],-1)
