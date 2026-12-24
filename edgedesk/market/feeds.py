"""Read-only broker adapters and public daily history. Feed identities stay separate."""
import csv, io, json, math, time
from urllib.parse import quote
from urllib.request import urlopen
from concurrent.futures import ThreadPoolExecutor
from edgedesk.paths import ROOT
from edgedesk.market.research import cli, SYMS, now, DT, IST, request
from edgedesk.analytics.lab import walk
from edgedesk.analytics.experiments import compare

INDICES={'NIFTY':'^NSEI','BANKNIFTY':'^NSEBANK','SENSEX':'^BSESN'}
INDEX_NAMES={'NIFTY':'NSE:NIFTY 50','BANKNIFTY':'NSE:NIFTY BANK','SENSEX':'BSE:SENSEX'}
LOCAL=ROOT/'local'
MON='http://127.0.0.1:8810/api/'
def stamp():
    return now().isoformat(timespec='seconds')

def public_history(s):
    ticker=INDICES.get(s,s+'.NS')
    data=request('https://query1.finance.yahoo.com/v8/finance/chart/'+quote(ticker)+'?interval=1d&range=5y')['chart']['result'][0]
    if data['meta']['symbol']!=ticker: raise ValueError('Unexpected ticker')
    q=data['indicators']['quote'][0]
    adj=data['indicators']['adjclose'][0]['adjclose']
    rows=[]
    t=now()
    for i,ts in enumerate(data['timestamp']):
        day=DT.fromtimestamp(ts,IST).replace(hour=15,minute=30,second=0,microsecond=0)
        if day>t or (rows and day<=rows[-1][0]): continue
        o,h,l,c,v=[q[k][i] for k in ('open','high','low','close','volume')]
        if not all([o,h,l,c,adj[i]]) or not (0<l<=min(o,c)<=max(o,c)<=h): continue
        scale=adj[i]/c
        rows.append([day,o*scale,h*scale,l*scale,adj[i],v or 0])
    return rows

def histories(cost,series=None):
    def get(s):
        try:
            bars=public_history(s)
            if series is not None: series[s]=bars
            out=walk(bars,cost)
            out['comparison']=compare(bars,cost)
            out.update(start=bars[0][0].date().isoformat(),end=bars[-1][0].date().isoformat(),count=len(bars))
            return s,out
        except Exception as e:
            return s,dict(summary='Daily data unavailable · '+type(e).__name__,folds=[])
    with ThreadPoolExecutor(2) as pool: return dict(pool.map(get,SYMS))

def synthetic_history(cost,series=None):
    """Deterministic, entirely fictional teaching data. No remote traffic."""
    from datetime import timedelta
    import random
    samples={}
    for symbol in SYMS:
        rng=random.Random('series:'+symbol)
        day=DT(2025,2,14,15,30,tzinfo=IST)
        days=[]
        while len(days)<940:
            if day.weekday()<5: days.append(day)
            day-=timedelta(days=1)
        bars=[]
        price=800.
        for day in reversed(days):
            opening=price*math.exp(rng.gauss(0,.005))
            price=opening*math.exp(rng.gauss(.0002,.013))
            bars.append([day,opening,max(opening,price)*1.003,min(opening,price)*.997,price,10000])
        if series is not None: series[symbol]=bars
        samples[symbol]=dict(comparison=compare(bars,cost),folds=[],summary='Fictional daily comparison only.')
    return samples

def daily_bundle(cost,demo=False):
    """Keep a single data vintage for the individual and multi-stock studies."""
    series={}
    results=(synthetic_history if demo else histories)(cost,series)
    try:
        from edgedesk.analytics import quant_lab
        quant=quant_lab.build(series,cost,SYMS)
        json.dumps(quant,allow_nan=False)
    except Exception as exc:
        quant={'errors':['Quant lab unavailable · '+type(exc).__name__]}
    return dict(histories=results,quant=quant)

def indices():
    out={}
    for s,ticker in INDICES.items():
        try:
            d=request('https://query1.finance.yahoo.com/v8/finance/chart/'+quote(ticker)+'?interval=5m&range=1d')['chart']['result'][0]
            m=d['meta']
            out[s]=dict(price=m['regularMarketPrice'],change=(m['regularMarketPrice']/m['chartPreviousClose']-1)*100,
                        stamp=DT.fromtimestamp(m['regularMarketTime'],IST).isoformat(),source='Yahoo')
        except Exception: continue
    return out

def universe():
    """Only NSE cash names also present as single-stock futures underlyings."""
    path=LOCAL/'universe.json'
    if path.exists():
        cache=json.loads(path.read_text())
        if cache['date']==str(now().date()): return cache['symbols']
    eq=set()
    fut=set()
    with urlopen('https://api.kite.trade/instruments',timeout=25) as data:
        for row in csv.DictReader(io.TextIOWrapper(data,encoding='utf-8')):
            if row['exchange']=='NSE' and row['instrument_type']=='EQ': eq.add(row['tradingsymbol'])
            if row['segment']=='NFO-FUT': fut.add(row['name'])
    names=sorted(eq & fut)
    if not 10<=len(names)<=480: raise ValueError('Check instrument master')
    LOCAL.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(date=str(now().date()),symbols=names)))
    return names

def kite_quotes(names=()):
    mapping={**INDEX_NAMES,**{s:'NSE:'+s for s in [*SYMS,*names]}}
    out={}
    keys=list(mapping.items())
    for n in range(0,len(keys),100):
        if n: time.sleep(1.15)
        batch=keys[n:n+100]
        result=cli('market','quote',*[key for s,key in batch])
        for s,key in batch:
            r=result.get(key)
            if not r or not r.get('last_price'): continue
            if s in SYMS and r.get('instrument_token')!=SYMS[s]: continue
            p=r['last_price']
            prev=r.get('ohlc',{}).get('close')
            ts=DT.fromisoformat(r['timestamp'])
            ts=ts.astimezone(IST) if ts.tzinfo else ts.replace(tzinfo=IST)
            out[s]=dict(price=p,change=100*(p/prev-1) if prev else None,stamp=ts.isoformat(),source='Kite')
    if not out: raise ValueError('Empty quote response')
    return out

def public_board():
    data=request('https://www.nseindia.com/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol=SECURITIES%20IN%20F%26O')['data']
    out={}
    for row in data['data']:
        if row.get('series')!='EQ' or not row.get('lastPrice') or not row.get('previousClose'): continue
        try:
            at=DT.strptime(row.get('lastUpdateTime') or data['timestamp'],'%d-%b-%Y %H:%M:%S').replace(tzinfo=IST)
            change=(row['lastPrice']/row['previousClose']-1)*100
            out[row['symbol']]=dict(price=row['lastPrice'],change=change,source='NSE public',stamp=at.isoformat())
        except (KeyError,ValueError,TypeError): continue
    return out

def monetry_board():
    rows=request(MON+'sm/live')['stocks']
    return {x['sym']:dict(price=x['ltp'],change=x['pct'],source='Monetry / '+str(x.get('src','unknown')),stamp=None)
            for x in rows if x.get('ltp') and x.get('pct') is not None}

def ticks(update):
    """Subscribe to Angel ticks via Monetry SSE. Never pass a tick to the signal engine."""
    with urlopen(MON+'rt/stream',timeout=22) as res:
        for raw in res:
            if not raw.startswith(b'data: '): continue
            out={}
            for s,v in json.loads(raw[6:]).items():
                if s not in SYMS and s not in INDICES: continue
                p,_,_,_,prev,_,ts=v
                if not p or not ts: continue
                out[s]=dict(price=p,change=100*(p/prev-1) if prev else None,
                            stamp=DT.fromtimestamp(ts,IST).isoformat(),source='Angel One')
            if out: update(out)
