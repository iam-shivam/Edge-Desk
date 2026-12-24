"""Small read-only client for NSE's two public Streamable HTTP MCP servers.

Only explicit research tools are allowed. No assistant, broker or journal context
is sent. Public EOD prices are raw and never feed the strategy/alert pipeline.
"""
from datetime import date, timedelta
from calendar import monthrange
import http.client
import json
import math
import re
import sqlite3
import threading
import time
from edgedesk.paths import ROOT
from edgedesk.market.research import now, IST, DT

ENDPOINTS = {
    'history': ('/bhavcopy/cm/mcp', {'get_stock_history', 'get_corporate_actions'}),
    'market': ('/cmmkt/mcp', {'cm_get_live_market_data', 'cm_get_equity_stocks'}),
}
CACHE = ROOT / 'local' / 'nse.sqlite3'
MONTHS = (1, 3, 6, 12, 36, 60)
HISTORY_LOCK = threading.Lock()
MAX_RESPONSE = 5_000_000

class FeedError(Exception):
    pass

def read_message(resp, message_id):
    """Accept either MCP JSON or an event-stream response for our request ID."""
    if resp.headers.get_content_type() == 'text/event-stream':
        buf, size = [], 0
        while size < MAX_RESPONSE:
            line = resp.readline(MAX_RESPONSE-size)
            size += len(line)
            if line.startswith(b'data:'):
                buf.append(line[5:].strip())
            if not line.strip() and buf:
                msg = json.loads(b'\n'.join(buf))
                if msg.get('id') == message_id:
                    return msg
                buf.clear()
            if not line:
                break
        raise FeedError('No matching response')
    raw = resp.read(MAX_RESPONSE+1)
    if len(raw)>MAX_RESPONSE:
        raise FeedError('Oversized response')
    obj = json.loads(raw)
    if obj.get('id') != message_id:
        raise FeedError('Unexpected response ID')
    return obj

class Client:
    def __init__(self, service):
        self.path, self.allowed = ENDPOINTS[service]
        self.headers = {'Content-Type':'application/json','Accept':'application/json, text/event-stream',
                        'User-Agent':'EdgeDesk/2.1'}
        self.seq = 0
        self.conn = http.client.HTTPSConnection('mcp.nseindia.in',timeout=14)

    def __enter__(self):
        try:
            init = self.post('initialize',dict(protocolVersion='2025-03-26',capabilities={},
                clientInfo={'name':'EdgeDesk','version':'2.1'}))
            self.headers['MCP-Protocol-Version'] = init['protocolVersion']
            self.post('notifications/initialized', {}, notify=True)
            return self
        except Exception:
            self.conn.close()
            raise

    def __exit__(self,*exc):
        self.conn.close()

    def post(self, method, params, notify=False):
        self.seq += 1
        obj = dict(jsonrpc='2.0', method=method, params=params)
        if not notify:
            obj['id'] = self.seq
        self.conn.request('POST',self.path,json.dumps(obj).encode(),self.headers)
        with self.conn.getresponse() as r:
            if r.status not in (200,202):
                raise FeedError('NSE HTTP '+str(r.status))
            if method == 'initialize' and r.getheader('Mcp-Session-Id'):
                self.headers['Mcp-Session-Id'] = r.getheader('Mcp-Session-Id')
            if notify:
                r.read(4096)
                return
            result = read_message(r,self.seq)
            if 'error' in result or 'result' not in result:
                raise FeedError('MCP request failed')
            return result['result']

    def call(self, name, **arguments):
        if name not in self.allowed:
            raise ValueError('Unsupported NSE tool')
        reply = self.post('tools/call', dict(name=name,arguments=arguments))
        if reply.get('isError'):
            raise FeedError('Tool unavailable')
        obj = reply.get('structuredContent')
        if obj is None:
            obj = json.loads(reply['content'][0]['text'])
        if isinstance(obj,dict) and obj.get('error'):
            raise FeedError('Data unavailable')
        return obj

def validate(symbol, months):
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9&.\-]{0,29}',symbol) or months not in MONTHS:
        raise ValueError('Invalid ticker or period')

def shift(d, months):
    y,m = divmod(d.year*12+d.month-1-months,12)
    return date(y,m+1,min(d.day,monthrange(y,m+1)[1]))

def number(x):
    x = float(str(x).replace(',','').strip())
    if not math.isfinite(x):
        raise ValueError('Non-finite value')
    return x

def parse_bar(row, symbol):
    if row['symbol']!=symbol or row.get('series','EQ')!='EQ':
        raise ValueError('Different symbol or series')
    day = date.fromisoformat(row['date'])
    o,h,l,c,v = [number(row[k]) for k in ('open','high','low','close','volume')]
    if not (0 < l <= min(o,c) <= max(o,c) <= h and v>=0):
        raise ValueError('Invalid OHLCV')
    return [day.isoformat(),o,h,l,c,int(v)]

def empty(symbol,months):
    end = now().date()
    return dict(symbol=symbol,start=shift(end,months).isoformat(),end=end.isoformat(),
        bars=[],actions=[],note='NSE Bhavcopy · raw EQ prices, unadjusted for splits, bonuses or demergers.',
        errors=[],retrieved=now().isoformat(timespec='seconds'))
def history(client, symbol, months):
    validate(symbol, months)
    out = empty(symbol,months)
    errors, bars = out['errors'], {}
    end = date.fromisoformat(out['end'])
    start = date.fromisoformat(out['start'])
    cursor = end
    skipped = 0
    non_eq = set()
    try:
        for _ in range(22):
            if cursor < start: break
            duration = min(3, max(1,(cursor.year-start.year)*12+cursor.month-start.month))
            page = client.call('get_stock_history', symbol=symbol, months=duration, endDate=cursor.isoformat())
            if page.get('symbol')!=symbol or not isinstance(page.get('data'),list):
                raise FeedError('Bad history')
            for row in page['data']:
                try:
                    if row.get('symbol')==symbol and row.get('series','EQ')!='EQ':
                        day=date.fromisoformat(row['date'])
                        if start<=day<=end: non_eq.add(day.isoformat())
                        continue
                    item = parse_bar(row,symbol)
                    if out['start']<=item[0]<=cursor.isoformat():
                        bars[item[0]] = item
                except (ValueError,TypeError,KeyError):
                    skipped += 1
            if page.get('from_date') and date.fromisoformat(page['from_date'])<=start:
                break
            nxt = page.get('next_end_date')
            if not nxt:
                if not bars or min(bars)>(start+timedelta(days=7)).isoformat():
                    errors.append('No earlier history returned by NSE. Check the available dates.')
                break
            previous = date.fromisoformat(nxt)
            if previous>=cursor: raise FeedError('Pagination stalled')
            cursor = previous
        else:
            errors.append('Page limit reached. History may be incomplete.')
    except (FeedError, OSError, http.client.HTTPException, ValueError, KeyError, TypeError, IndexError, AttributeError):
        errors.append('Incomplete price history. Check the symbol and available dates, or retry later.')
    out['bars'] = [bars[k] for k in sorted(bars)]
    if skipped: errors.append(f'{skipped} invalid records omitted.')
    out['excluded']=sorted(non_eq.difference(bars))
    if not bars: errors.append('No daily EQ bars returned for this symbol and period.')
    try:
        actions = client.call('get_corporate_actions',symbol=symbol,fromDate=out['start'],toDate=out['end'])
        if actions.get('symbol')!=symbol: raise FeedError('Unexpected ticker')
        for row in actions['actions']:
            ex = date.fromisoformat(row['exDate'])
            if start<=ex<=end:
                out['actions'].append(dict(date=ex.isoformat(),type=str(row['actionType'])[:60],
                                           detail=str(row['purpose'])[:300]))
        out['actions'].sort(key=lambda x:x['date'],reverse=True)
    except (FeedError, OSError, http.client.HTTPException, ValueError, KeyError, TypeError, IndexError, AttributeError):
        errors.append('Corporate actions unavailable or incomplete. Do not infer there were none.')
    return out

def research(symbol='RELIANCE',months=60,*,max_age=3600):
    """Coalesce simultaneous requests. Cache a complete result within one IST day."""
    validate(symbol,months)
    CACHE.parent.mkdir(exist_ok=True)
    item = empty(symbol, months)
    if not HISTORY_LOCK.acquire(timeout=65):
        item['errors'].append('Another query is still running. Retry shortly.')
        return item
    try:
        db = sqlite3.connect(CACHE)
        try:
            db.execute('create table if not exists reports(symbol text,months integer,at real,body text,primary key(symbol,months))')
            cached = db.execute('select at,body from reports where symbol=? and months>=? and at>? order by months limit 1',
                                (symbol,months,time.time()-max(0,min(max_age,3600)))).fetchone()
            if cached:
                payload = json.loads(cached[1])
                if payload['end']==item['end']:
                    payload['start']=item['start']
                    payload['bars']=[r for r in payload['bars'] if r[0]>=item['start']]
                    payload['actions']=[a for a in payload['actions'] if a['date']>=item['start']]
                    payload['excluded']=[d for d in payload.get('excluded',[]) if d>=item['start']]
                    if payload['bars']: return payload
            try:
                with Client('history') as c:
                    item=history(c,symbol,months)
            except (FeedError,OSError,http.client.HTTPException,ValueError,KeyError,TypeError,AttributeError):
                item['errors'].append('NSE Bhavcopy unavailable. Try again later.')
            if item['bars'] and not item['errors']:
                with db:
                    db.execute('delete from reports where at<?',(time.time()-86400,))
                    db.execute('insert or replace into reports values(?,?,?,?)',
                               (symbol,months,time.time(),json.dumps(item,allow_nan=False)))
            return item
        finally:
            db.close()
    finally:
        HISTORY_LOCK.release()

def shares(value):
    match = re.fullmatch(r'([\d.]+)\s*(K|L|CR|M)?',str(value).strip().replace(',','').upper())
    if not match: return None
    return round(number(match[1])*{None:1,'K':1000,'L':100000,'CR':10000000,'M':1000000}[match[2]])

def mover_side(client,side):
    response = client.call('cm_get_live_market_data',index=side)
    if response['index']!=side: raise FeedError('Unexpected market side')
    data = response['data']['allSec']
    ts = DT.strptime(data['timestamp'],'%d-%b-%Y %H:%M:%S').replace(tzinfo=IST).isoformat()
    result = {}
    for r in data['data']:
        try:
            if r['series']!='EQ': continue
            p,chg = number(r['ltp']),number(r['perChange'])
            if p<=0 or (chg<=0 if side=='gainers' else chg>=0): continue
            result[r['symbol']] = dict(symbol=r['symbol'],price=p,change=chg,
                                       volume=shares(r.get('trade_quantity')),stamp=ts)
        except (KeyError,ValueError,TypeError): continue
    return ts,sorted(result.values(),key=lambda x:-abs(x['change']))[:10]

def movers():
    rows, stamps, errors = [],[],[]
    try:
        with Client('market') as c:
            for side in ('gainers','loosers'): # NSE spells its wire value "loosers".
                try:
                    ts,items = mover_side(c,side)
                    if not items: raise FeedError('Empty mover list')
                    rows.extend(items)
                    stamps.append(ts)
                except (FeedError,OSError,http.client.HTTPException,ValueError,KeyError,TypeError,IndexError,AttributeError):
                    errors.append('Gainers unavailable.' if side=='gainers' else 'Losers unavailable.')
    except (FeedError,OSError,http.client.HTTPException,ValueError,KeyError,TypeError,AttributeError):
        errors.append('NSE cash market unavailable.')
    if len(set(stamps))>1: errors.append('Different exchange timestamps. Earlier time shown.')
    note = 'NSE CM Market · delayed · EQ names from the All Securities lists. Volume is approximate. '
    return dict(rows=rows,stamp=min(stamps,default=''),errors=errors,note=note+' '.join(errors))
