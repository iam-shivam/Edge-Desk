"""Local NSE research. Only closed bars. No trading endpoints."""
import argparse, base64, csv, json, math, os, random, sqlite3, statistics as st, subprocess, time
from datetime import datetime as DT, timedelta as TD, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parent
IST=timezone(TD(hours=5,minutes=30))
STEP=TD(minutes=5)
SYMS={'RELIANCE':738561,'INFY':408065,'HDFCBANK':341249,'ICICIBANK':1270529,'SBIN':779521,'TCS':2953217}
def now(): return DT.now(IST)
def request(url,data=None,headers=None):
    with urlopen(Request(url,data,headers or {'User-Agent':'Mozilla/5.0'}),timeout=15) as r:
        return json.load(r)

def demo(sym):
    rng=random.Random(sym)
    p=[1450,1610,960,1340,815,3120][list(SYMS).index(sym)]
    for i in range(42):
        t=DT(2025,1,6,9,15,tzinfo=IST)+TD(days=i)
        if t.weekday()>4: continue
        drift=rng.uniform(-.00035,.00035)
        for j in range(75):
            o=p
            p*=1+rng.gauss(drift,.0016)
            yield [t+j*STEP,o,max(o,p)*1.0005,min(o,p)*.9995,p,rng.randint(20000,200000)]

def executable():
    import shutil
    tool=ROOT/'tools'/'kite.exe'
    return shutil.which('kite') or (str(tool) if tool.is_file() else 'kite')

def cli(*args):
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('TG_','WA_','TW_','EDGE_OPENALGO_','EDGE_PG_','EDGE_KITE_','EDGE_REDIS_'))}
    return json.loads(subprocess.check_output([executable(),'--json',*args],timeout=25,
        env=env,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))

def fetch(mode,s,t):
    if mode=='demo': return list(demo(s))
    if mode=='kite':
        fmt='%Y-%m-%d %H:%M:%S'
        d=cli('historical','candles','--instrument-token',str(SYMS[s]),'--interval','5minute','--from',(t-TD(days=30)).strftime(fmt),'--to',t.strftime(fmt))
        rows=d['candles'] if isinstance(d,dict) else d
    elif mode=='monetry':
        d=request('http://127.0.0.1:8810/api/sm/chart?sym='+s+'&tf=5m')
        if d['sym']!=s: raise ValueError()
        rows=d['candles']
    else:
        d=request('https://query1.finance.yahoo.com/v8/finance/chart/'+s+'.NS?interval=5m&range=1mo')['chart']['result'][0]
        if d['meta']['symbol']!=s+'.NS': raise ValueError()
        q=d['indicators']['quote'][0]
        rows=zip(d['timestamp'],*(q[k] for k in 'open high low close volume'.split()))
    bars={}
    for row in rows:
        if isinstance(row,dict): row=[row.get('time',row.get('date'))]+[row[k] for k in 'open high low close volume'.split()]
        a,o,h,l,c,v=list(row)[:6]
        if None in (o,h,l,c,v): continue
        a=DT.fromtimestamp(a,IST) if isinstance(a,(float,int)) else DT.fromisoformat(a)
        a=a.astimezone(IST) if a.tzinfo else a.replace(tzinfo=IST)
        if a+STEP>t or a.weekday()>4 or not 555<=a.hour*60+a.minute<930 or a.minute%5 or a.second: continue
        if not (0<l<=min(o,c)<=max(o,c)<=h and v>=0 and math.isfinite(h+v)): continue
        bars[a]=[a,o,h,l,c,v]
    return [bars[k] for k in sorted(bars)]

def window(t):
    return 'Open' if t.hour<11 else 'Midday' if t.hour<14 else 'Close'
def stats(values):
    return [len(values),round(st.mean(values),2),round(100*sum(x>0 for x in values)/len(values))] if values else [0,None,None]
def analyse(bars,cost):
    days={}
    for b in bars: days.setdefault(b[0].date(),[]).append(b)
    results=[]
    sessions={k:[] for k in ('Open','Midday','Close')}
    returns={}
    history={}
    latest=None
    skipped=0
    for day,bs in days.items():
        latest=None
        if bs[0][0].strftime('%H%M')!='0915' or any(b[0]!=bs[0][0]+i*STEP for i,b in enumerate(bs)):
            skipped+=1
            continue
        for i,(t,o,h,l,c,v) in enumerate(bs):
            sessions[window(t)].append([(h-l)/o*1e4,v])
            if i: returns[t]=c/bs[i-1][4]-1
            past=history.setdefault(i,[])
            rv=v/st.median(past) if past and st.median(past)>0 else None
            past.append(v)
            if i<12:
                latest=dict(label='Warming up',passed=False,hi=None,lo=None,rv=rv,er=None,trend='Pending',vol='Pending',side=0)
                continue
            prior=bs[i-12:i]
            hi=max(x[2] for x in prior)
            lo=min(x[3] for x in prior)
            closes=[x[4] for x in prior]+[c]
            er=abs(c-closes[0])/(sum(abs(a-b) for a,b in zip(closes,closes[1:])) or 1)
            trend='Trend' if er>=.4 else 'Range'
            vol='High' if (hi-lo)/c>=.008 else 'Low'
            side=1 if c>hi else -1 if c<lo else 0
            sweep=not side and (h>hi or l<lo)
            passed=bool(side and er>=.4 and rv and rv>=1.5 and len(past)>5)
            label=('Up' if side>0 else 'Down')+(' breakout' if passed else ' · filtered') if side else 'Wick rejection' if sweep else 'Inside range'
            latest=dict(label=label,passed=passed,hi=hi,lo=lo,rv=rv,er=er,trend=trend,vol=vol,side=side)
            if not side or i+6>=len(bs): continue
            level=hi if side>0 else lo
            f=bs[i+1:i+7]
            def pnl(k): return side*(f[-1][4]/f[k][1]-1)*1e4-cost
            entries={'Next open':pnl(0)}
            if side*(f[0][4]-c)>0: entries['Confirmation']=pnl(1)
            for name,price in [('Retest',level),('Pullback',(level+c)/2)]:
                for j,x in enumerate(f[:3]):
                    if x[3]<=price<=x[2] and side*(x[4]-price)>0:
                        entries[name]=pnl(j+1)
                        break
            results.append((trend,vol,window(t),passed,side*(f[-1][4]-level)<=0,entries))
    if not latest: raise ValueError('Insufficient continuous bars')
    latest.update(series=[[x[0].strftime('%H:%M')]+[round(y,2) for y in x[1:]] for x in bs],
        stamp=(bs[-1][0]+STEP).isoformat(),change=100*(bs[-1][4]/bs[0][1]-1),skipped=skipped,
        groups={k:stats([r[5]['Next open'] for r in results if test(r)]) for k,test in
        [('All breaks',lambda r:True),('Qualified',lambda r:r[3]),('Filtered out',lambda r:not r[3])]+[(k,lambda r,k=k:k in r[:3]) for k in ('Trend','Range','High','Low','Open','Midday','Close')]},
        failures=sum(r[4] for r in results),entries={k:stats([r[5][k] for r in results if k in r[5]]) for k in ('Next open','Confirmation','Retest','Pullback')},
        sessions={k:[round(st.mean(z),1) for z in zip(*v)] for k,v in sessions.items()})
    return latest,returns
