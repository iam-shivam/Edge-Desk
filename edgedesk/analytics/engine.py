"""Signal engine, offline evidence and summary generation."""
import json, sqlite3, statistics, time, http.client
from edgedesk.market.research import SYMS, DT, now, TD, fetch, analyse
from edgedesk.analytics.desk import fresh, alert, journal
from edgedesk.market.feeds import LOCAL, stamp
from edgedesk.analytics.lab import smart
from edgedesk.trading import paper

def session(t):
    return t.weekday()<5 and 555<=t.hour*60+t.minute<930

def phase(t):
    m=t.hour*60+t.minute
    return 'Morning' if m<660 else 'Midday' if m<840 else 'Afternoon' if m<930 else 'Closing'

def correlate(returns):
    out={}
    for s,r in returns.items():
        pairs={}
        for peer,other in returns.items():
            if s==peer: continue
            times=sorted(r.keys() & other.keys())[-75:]
            if len(times)<30: continue
            try: pairs[peer]=round(statistics.correlation([r[k] for k in times],[other[k] for k in times]),3)
            except statistics.StatisticsError: continue
        out[s]=pairs
    return out

def opened(isolated=False):
    if not isolated:
        LOCAL.mkdir(exist_ok=True)
    db=sqlite3.connect(':memory:' if isolated else LOCAL/'edge.sqlite3',timeout=10)
    db.execute('pragma journal_mode=WAL')
    db.execute('create table if not exists events(id text primary key,status text)')
    db.execute('''create table if not exists observations(
        source text,symbol text,stamp text,price real,label text,qualified integer,
        primary key(source,symbol,stamp))''')
    return db

def scan(source,cost,channels,observe_bars=None,*,isolated=False):
    t=now()
    data,rets,errors={},{},[]
    db=opened(True) if isolated else opened()
    try:
        for s in SYMS:
            if source!='demo': time.sleep(.55)
            try:
                bars=fetch(source,s,t)
                if observe_bars is not None:
                    try:
                        observe_bars(s,bars,t)
                    except (ValueError, TypeError, ArithmeticError):
                        errors.append(s+' · replay history unavailable')
                d,r=analyse(bars,cost)
                d['structure']=smart(bars)
                d['price']=d['series'][-1][4]
                data[s],rets[s]=d,r
            except Exception as e:
                errors.append(s+' · '+type(e).__name__+' · no continuous session')
                continue
            with db:
                db.execute('insert or ignore into observations values(?,?,?,?,?,?)',
                           (source,s,d['stamp'],d['price'],d['label'],int(d['passed'])))
                if source=='kite' and not isolated:
                    signal=d if fresh(d,now()) and DT.fromisoformat(d['stamp']).hour*60+DT.fromisoformat(d['stamp']).minute<=900 else None
                    paper.process(db,s,bars,signal,cost)
            if source=='kite' and not isolated:
                for ch in channels: alert(db,s,d,ch)
        for s,pairs in correlate(rets).items(): data[s]['corr']=pairs
        ledger=paper.overview(db)
        ledger['trades']=ledger['trades'][:200]
        log=db.execute('select id,status from events order by rowid desc limit 40').fetchall()
        history=db.execute('select symbol,stamp,price,label from observations where source=? and qualified=1 order by stamp desc limit 40',(source,)).fetchall()
        if source=='demo':
            ledger=dict(trades=[],closed=0,win=None,drawdown=0,net=0)
            log=[]
        try: j=journal() if source!='demo' and not isolated else {}
        except Exception:
            errors.append('Invalid journal.csv format')
            j={}
        return dict(data=data,errors=errors,ledger=ledger,alerts=log,history=history,journal=j,
                    generated=stamp(),phase=phase(t),source=source,cost=cost,channels=channels)
    finally: db.close()

def summary(d):
    """Deterministic summary. No model output is allowed to change trade logic."""
    rows=d.get('data',{})
    if not rows: return ['No usable session. Check the feed before interpreting any results.']
    dates={x['stamp'] for x in rows.values()}
    lines=[]
    if len(dates)>1: lines.append('Mixed bar times. Comparisons below include asynchronous closes.')
    best=max(rows,key=lambda k:rows[k]['change'])
    worst=min(rows,key=lambda k:rows[k]['change'])
    positive=sum(x['change']>0 for x in rows.values())
    lines.append(f"{positive} of {len(rows)} above the open. Strongest {best} {rows[best]['change']:+.2f}%, weakest {worst} {rows[worst]['change']:+.2f}%.")
    hits=[k+' '+x['label'] for k,x in rows.items() if x['passed']]
    lines.append('Qualifying breaks · '+', '.join(hits) if hits else 'No qualifying break on the latest available bars.')
    loud=max(rows,key=lambda k:rows[k]['rv'] or 0)
    if rows[loud]['rv'] is not None:
        lines.append(f"{loud} has the highest relative volume at {rows[loud]['rv']:.2f}× its time-of-day median.")
    poor=[k for k,x in rows.items() if x['groups']['Qualified'][0] and x['groups']['Qualified'][1]<=0]
    if poor: lines.append('Mean qualified return was nonpositive after assumed costs for '+', '.join(poor)+'.')
    return lines

def local_note(lines,model):
    """Optional opt-in Ollama. Input is aggregate scanner text only."""
    conn=http.client.HTTPConnection('127.0.0.1',11434,timeout=75)
    try:
        payload=dict(model=model,stream=False,options=dict(temperature=0,num_predict=160),
            prompt='Summarize these observations in two factual sentences. Include a sample limitation. No advice, predictions or new figures. '+' '.join(lines))
        conn.request('POST','/api/generate',json.dumps(payload).encode(),{'Content-Type':'application/json'})
        res=conn.getresponse()
        if res.status!=200: raise ValueError('Model unavailable')
        return json.loads(res.read(100000))['response'][:1400]
    finally: conn.close()
