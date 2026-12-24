"""Original single-file dashboard renderer and alert helpers."""
import argparse
import base64
import csv
import json
import math
import os
import sqlite3
import statistics as st
import time
from urllib.parse import urlencode

from edgedesk.paths import ROOT, TEMPLATES
from edgedesk.market.research import DT, IST, STEP, SYMS, TD, analyse, fetch, now, request, stats


def send(channel,msg):
    e=os.environ
    if channel=='telegram':
        result=request('https://api.telegram.org/bot'+e['TG_TOKEN']+'/sendMessage',urlencode(dict(chat_id=e['TG_CHAT'],text=msg)).encode())
        if not result.get('ok'): raise ValueError()
    else:
        sid=e['TW_SID']
        key=base64.b64encode((sid+':'+e['TW_TOKEN']).encode()).decode()
        body=dict(From='whatsapp:'+e['WA_FROM'],To='whatsapp:'+e['WA_TO'],ContentSid=e['WA_TEMPLATE'],ContentVariables=json.dumps({'1':msg}))
        result=request('https://api.twilio.com/2010-04-01/Accounts/'+sid+'/Messages.json',urlencode(body).encode(),{'Authorization':'Basic '+key})
        if not result.get('sid') or result.get('error_code'): raise ValueError()

def fresh(d,t):
    end=DT.fromisoformat(d['stamp'])
    return d['passed'] and TD(0)<=t-end<STEP and t.weekday()<5 and 555<=t.hour*60+t.minute<930

def alert(db,s,d,channel):
    if not fresh(d,now()): return
    key=channel+s+d['stamp']
    with db:
        if not db.execute('insert or ignore into events values (?,?)',(key,'pending')).rowcount: return
    level=d['hi'] if d['side']>0 else d['lo']
    msg=f"Kite research | {s} {d['label']} | {d['stamp'][:16]} IST | close {d['series'][-1][4]} | range boundary {level:.2f} | relative volume {d['rv']:.2f}x | no order"
    try:
        send(channel,msg)
        status='accepted'
    except Exception:
        status='unconfirmed'
    print(channel,s,status,flush=True)
    with db: db.execute('update events set status=? where id=?',(status,key))

def journal():
    path=ROOT/'journal.csv'
    if not path.exists(): return {}
    groups={}
    with path.open(encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            hour=DT.strptime(r['time_ist'],'%Y-%m-%d %H:%M').strftime('%H:00')
            val=float(r['net_inr'])
            if not math.isfinite(val): raise ValueError()
            for key in ('Setup · '+r['setup'], 'Hour · '+hour,'Tag · '+(r['mistake'] or 'Untagged')):
                groups.setdefault(key,[]).append(val)
    return {k:stats(v) for k,v in sorted(groups.items(),key=lambda x:st.mean(x[1]),reverse=True)}

def scan(args):
    data,rets,errors={},{},[]
    t=now()
    for s in SYMS:
        try:
            data[s],rets[s]=analyse(fetch(args.source,s,t),args.cost)
        except Exception as ex:
            errors.append(s+' unavailable ('+type(ex).__name__+')')
        if args.source!='demo': time.sleep(.6)
    for s,d in data.items():
        d['corr']={}
        for other,r in rets.items():
            keys=sorted(rets[s].keys() & r.keys())[-75:]
            if other!=s and len(keys)>=30:
                try: d['corr'][other]=round(st.correlation([rets[s][k] for k in keys],[r[k] for k in keys]),2)
                except st.StatisticsError: pass
    try: j=journal()
    except Exception:
        j={}
        errors.append('Check journal.csv format')
    if args.notify:
        with sqlite3.connect(ROOT/'alerts.db') as db:
            db.execute('create table if not exists events(id text primary key,status text)')
            for s,d in data.items():
                for ch in args.notify: alert(db,s,d,ch)
    payload=json.dumps(dict(data=data,errors=errors,source=args.source,cost=args.cost,journal=j,generated=t.strftime('%d %b %Y %H:%M'),channels=args.notify or []),allow_nan=False).replace('<',r'\u003c')
    page=(TEMPLATES/'layout.html').read_text(encoding='utf8').replace('/*PAYLOAD*/null',payload)
    if args.watch: page=page.replace('<head>','<head><meta http-equiv="refresh" content="60">')
    path=ROOT/('Demo.html' if args.source=='demo' else 'Market.html')
    tmp=path.with_suffix('.tmp')
    tmp.write_text(page,encoding='utf8')
    tmp.replace(path)
    print(t,len(data),'symbols',errors,path,flush=True)
    return len(data)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('source',choices=['demo','public','monetry','kite'],default='demo',nargs='?')
    p.add_argument('--cost',type=float,default=10)
    p.add_argument('--watch',action='store_true')
    p.add_argument('--notify',choices=['telegram','whatsapp'],nargs='+')
    a=p.parse_args()
    if a.notify and a.source!='kite': p.error('Notifications require Kite')
    if not 0<=a.cost<=10000: p.error('Invalid round-trip basis points')
    while True:
        count=scan(a)
        if not a.watch: raise SystemExit(0 if count else 1)
        t=now()
        time.sleep(310-(t.minute%5*60+t.second))


if __name__ == "__main__":
    main()
