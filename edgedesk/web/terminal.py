"""Edge Desk server. Single local user, loopback only, no arbitrary file serving."""
import argparse, json, threading, time, os, shutil, sys, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs
from edgedesk.market import feeds, context_feed, options_flow, nse_mcp
from edgedesk.analytics import engine
from edgedesk.integrations import private_bots, openalgo_quotes
from edgedesk.derivatives import derivatives
from edgedesk.risk import risk_examples
from edgedesk.paths import ROOT, TEMPLATES
from edgedesk.web.assets import ASSETS, asset_path
from edgedesk.market.research import now, TD, executable, SYMS, request

LOCK=threading.RLock()
STATE={'health':{},'ticks':{},'generated':None}

def put(**kwargs):
    with LOCK: STATE.update(kwargs)

def bot_status(channel,status):
    with LOCK:
        STATE.setdefault('bots',{})[channel]=status

def publish(name,fn):
    start=time.monotonic()
    try:
        value=fn()
        json.dumps(value,allow_nan=False)
        with LOCK:
            if name=='scanner':
                put(**value,brief=engine.summary(value),ai='')
            elif name=='histories':
                put(**value)
            elif name in ('nse_history','nse_market'):
                field='research' if name=='nse_history' else 'movers'
                combined={**STATE.get('nse',{}),field:value}
                combined['errors']=[e for k in ('research','movers') for e in combined.get(k,{}).get('errors',[])]
                put(nse=combined)
            else: put(**{name:value})
        status='OK' if name!='scanner' or not value['errors'] else 'Partial' if value['data'] else 'Unavailable'
        if name=='options' and not any(x.get('ok') for x in value.values()): status='Angel login required'
        if name=='context' and value.get('errors'): status='Partial'
        if name=='openalgo': status=value['status']
        if name in ('nse_history','nse_market') and value.get('errors'):
            status='Partial' if value.get('bars') or value.get('rows') else 'Unavailable'
        if name=='histories' and (value['quant'].get('errors') or any(
                not x.get('folds') and not x.get('comparison') for x in value['histories'].values())):
            status='Partial'
        if name in ('indices','board','quotes') and not value: status='Empty response'
    except Exception as e:
        status='Unavailable · '+type(e).__name__
        with LOCK:
            if name=='scanner': put(data={},errors=['Scan failed'],brief=[],ai='')
            elif name=='histories': put(histories={},quant={'errors':['Daily research worker unavailable']})
            elif name in ('nse_history','nse_market'):
                part='research' if name=='nse_history' else 'movers'
                put(nse={**STATE.get('nse',{}),part:{},'errors':['NSE worker unavailable']})
            else: put(**{name:{} if name!='ai' else ''})
    with LOCK:
        STATE['health'][name]=dict(status=status,stamp=feeds.stamp(),seconds=round(time.monotonic()-start,2))
    print(name,status,flush=True)
    return status

def quotes():
    try: names=feeds.universe()
    except Exception: names=[]
    return feeds.kite_quotes(names)

def mon_status():
    s=request(feeds.MON+'rt/status')
    return {k:s.get(k) for k in ('mode','state','subscribed','ticks','library')}

def option_data():
    flows = {s:options_flow.snapshot(s) for s in derivatives.SYMBOLS}
    for flow in flows.values():
        if flow.get("ok"):
            try:
                flow["analytics"] = derivatives.from_flow(flow)
            except ValueError as exc:
                flow["analytics_error"] = str(exc)
    return flows

def ticker(observer=None):
    def receive(values):
        with LOCK: STATE['ticks'].update(values)
        if observer is not None: observer(values)
    while True:
        try: feeds.ticks(receive)
        except Exception: pass
        put(ticks={})
        time.sleep(15)

def run_jobs(a):
    source=a.source
    demo=source=='demo'
    put(derivativeExamples=derivatives.examples(),riskExamples=risk_examples.examples())
    put(source=source,cost=a.cost,channels=a.notify,kiteInstalled=bool(shutil.which(executable()) or Path(executable()).is_file()))
    def scanner():
        options = {"isolated": True} if getattr(a, "workspace", None) else {}
        result=publish('scanner',lambda:engine.scan(source,a.cost,a.notify,getattr(a,'observe_bars',None),**options))
        if a.model and result=='OK':
            publish('ai',lambda:engine.local_note(STATE['brief'],a.model))
    def cycle(fn,seconds,afterhours):
        while True:
            fn()
            t=now()
            active=engine.session(t) or (t.weekday()<5 and 930<=t.hour*60+t.minute<940)
            freq=seconds if active else afterhours
            # Align five-minute scans shortly after candle close and also run after startup.
            if seconds==300 and active: delay=300-((t.minute*60+t.second-12)%300)
            else: delay=freq
            if not active:
                next_open=t.replace(hour=9,minute=15,second=10,microsecond=0)
                if next_open<=t: next_open+=TD(days=1)
                delay=min(freq,max(1,(next_open-t).total_seconds()))
            time.sleep(max(1,delay))
    tasks={'nse_market':(nse_mcp.movers,300,1800),'nse_history':(nse_mcp.research,3600,3600),
           'context':(context_feed.collect,900,3600),'histories':(lambda:feeds.daily_bundle(a.cost),21600,3600),
           'indices':(feeds.indices,300,1800),'monetry':(mon_status,60,300),
           'options':(option_data,90,900),'board':(feeds.monetry_board,60,900)}
    if source=='public': tasks['board']=(feeds.public_board,300,1800)
    if a.openalgo and not demo and not a.snapshot:
        tasks['openalgo']=(openalgo_quotes.fetch,60,900)
    if source=='kite':
        tasks['quotes']=(quotes,20,900)
        tasks.pop('board')
    if demo:
        tasks={'context':(context_feed.demo,0,0),'options':(lambda:{s:options_flow.demo(s) for s in ('NIFTY','BANKNIFTY')},0,0),
               'histories':(lambda:feeds.daily_bundle(a.cost,demo=True),0,0)}
    jobs=[(scanner,300,1800)]+[(lambda k=k,f=f:publish(k,f),x,y) for k,(f,x,y) in tasks.items()]
    if a.snapshot or demo:
        with ThreadPoolExecutor(5) as pool:
            for f in [pool.submit(j[0]) for j in jobs]: f.result()
        if not demo:
            examples={}
            for q in private_bots.EXAMPLES:
                try: examples[q]=private_bots.reply(q)
                except Exception: examples[q]='NSE reply unavailable at export time.'
            put(botExamples=examples)
    else:
        for ch in a.bots:
            bot_status(ch,dict(status='Starting',scheduled=ch in a.updates,subscribed=False,latest='Pending'))
        private_bots.launch(a.bots,a.updates,bot_status)
        for job in jobs: threading.Thread(target=cycle,args=job,daemon=True).start()
        threading.Thread(target=ticker,args=(getattr(a,'observe_quotes',None),),daemon=True).start()

def payload(team=False):
    with LOCK:
        state = STATE
        if team:
            # Never expose the personal CSV journal, automation settings or
            # scanner account through the shared market-data endpoint.
            public = ("source", "generated", "phase", "data", "errors", "cost", "brief",
                      "health", "context", "indices", "options", "board", "quotes", "nse",
                      "histories", "quant", "derivativeExamples", "riskExamples")
            state = {key: STATE[key] for key in public if key in STATE}
        return json.dumps(dict(state,heartbeat=feeds.stamp()),allow_nan=False,ensure_ascii=True,separators=(',',':'))

def page(snapshot=False):
    doc=(TEMPLATES/'index.html').read_text(encoding='utf8')
    if snapshot:
        from edgedesk.trading import paper_seed, exchange_example
        from edgedesk.streaming import market_pipe
        from edgedesk.backtesting import market_replay, study_audit
        from edgedesk.settlement import accounting, clearing, lifecycle, posttrade
        from edgedesk.risk import margin_engine
        put(accountingExample=accounting.example(), lifecycleExample=lifecycle.example(), marginExample=margin_engine.example(), clearingExample=clearing.example(),paperExample=paper_seed.example(),depthExample=paper_seed.depth_example(),
            exchangeExample=exchange_example.example(),
            streamExample=market_pipe.example(),
            replayExample=market_replay.example(),
            studyExample=study_audit.example(), settlementExample=posttrade.example(),
            derivativeExamples=derivatives.examples(),riskExamples=risk_examples.examples())
        for asset in ASSETS:
            code=asset_path(asset).read_text(encoding='utf8')
            if asset.endswith('.css'):
                doc=doc.replace(f'<link rel="stylesheet" href="/{asset}">','<style>'+code+'</style>')
            else:
                seed='<script>window.SNAPSHOT='+payload().replace('<',r'\u003c')+';</script>' if asset=='app.js' else ''
                doc=doc.replace(f'<script src="/{asset}"></script>',seed+'<script>'+code+'</script>')
    return doc

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        if self.headers.get('Host') not in ('127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port)):
            return self.send_error(403)
        if self.path!='/api/bot-preview': return self.send_error(404)
        if (STATE.get('source')=='demo' or self.headers.get('Sec-Fetch-Site') not in (None,'same-origin')
            or self.headers.get('Origin') not in (None,'http://'+self.headers['Host'])
            or self.headers.get_content_type()!='application/json'): return self.send_error(403)
        try:
            size=int(self.headers.get('Content-Length',0))
            if not 0<size<=2048: raise ValueError()
            text=json.loads(self.rfile.read(size))['text']
            if not isinstance(text,str) or not 0<len(text.strip())<=260: raise ValueError()
        except (TypeError,ValueError,KeyError): return self.send_error(400)
        try: answer=private_bots.reply(text)
        except Exception: return self.send_error(503)
        self.respond(json.dumps({'text':answer}),'application/json')

    def do_GET(self):
        if self.headers.get('Host') not in ('127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port)):
            return self.send_error(403)
        if self.path=='/': body,kind=page(),'text/html'
        elif self.path=='/api/state': body,kind=payload(),'application/json'
        elif self.path.startswith('/api/nse?'):
            if STATE.get('source')=='demo': return self.send_error(403)
            if self.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):
                return self.send_error(403)
            try:
                fields=parse_qs(self.path.partition('?')[2],strict_parsing=True,max_num_fields=2)
                symbol=fields['symbol'][0].strip().upper()
                months=int(fields['months'][0])
                nse_mcp.validate(symbol,months)
            except (ValueError,KeyError,IndexError): return self.send_error(400)
            try:
                body=json.dumps(nse_mcp.research(symbol,months),allow_nan=False)
                kind='application/json'
            except Exception: return self.send_error(503)
        elif self.path=='/api/health':
            with LOCK: body,kind=json.dumps(STATE['health']),'application/json'
        elif self.path.startswith('/') and self.path[1:] in ASSETS:
            body=asset_path(self.path[1:]).read_text(encoding='utf8')
            kind='text/css' if self.path.endswith('css') else 'text/javascript'
        else: return self.send_error(404)
        self.respond(body,kind)

    def respond(self,body,kind):
        raw=body.encode()
        self.send_response(200)
        self.send_header('Content-Type',kind+'; charset=utf-8')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        try: self.wfile.write(raw)
        except ConnectionError: pass

def parse(args=None):
    p=argparse.ArgumentParser()
    p.add_argument('--source',choices=['public','kite','monetry','demo'],default='public')
    p.add_argument('--notify',nargs='+',choices=['telegram','whatsapp'],default=[])
    p.add_argument('--bots',nargs='+',choices=['telegram','whatsapp'],default=[])
    p.add_argument('--updates',nargs='+',choices=['telegram','whatsapp'],default=[])
    p.add_argument('--cost',type=float,default=10)
    p.add_argument('--port',type=int)
    p.add_argument('--openalgo',action='store_true',help='Read local OpenAlgo quotes on port 5000. Defaults the dashboard to port 8766.')
    p.add_argument('--snapshot',action='store_true')
    p.add_argument('--model',default=os.getenv('EDGE_OLLAMA_MODEL',''))
    a=p.parse_args(args)
    if not 0<=a.cost<10000: p.error('Invalid cost')
    if a.port is None: a.port=8766 if a.openalgo else 8765
    if a.openalgo and (a.snapshot or a.source=='demo' or not os.getenv('EDGE_OPENALGO_KEY')):
        p.error('OpenAlgo requires a running non-demo service and EDGE_OPENALGO_KEY')
    if a.bots and (a.snapshot or a.source=='demo'): p.error('Private bots require the running non-demo service')
    if not set(a.updates).issubset(a.bots): p.error('Each scheduled channel needs --bots')
    for ch in a.bots:
        try: private_bots.validate_config(ch,ch in a.updates)
        except ValueError as err: p.error(str(err))
    if a.notify and (a.source!='kite' or a.snapshot): p.error('Use the running Kite service for notifications')
    if a.snapshot and a.source not in ('demo','public'): p.error('Export only public or demo snapshots')
    for ch in a.notify:
        keys=['TG_TOKEN','TG_CHAT'] if ch=='telegram' else ['TW_SID','TW_TOKEN','WA_FROM','WA_TO','WA_TEMPLATE']
        if not all(os.getenv(k) for k in keys): p.error('Missing credentials for '+ch)
    return a

def main():
    a=parse()
    if a.snapshot:
        run_jobs(a)
        put(journal={},ledger={},alerts=[],history=[],ticks={},monetry={},ai='',channels=[],bots={})
        STATE.pop('openalgo',None)
        if a.source!='demo': put(options={})
        target=ROOT/('Sample.html' if a.source=='demo' else 'Snapshot.html')
        if not STATE.get('data'): sys.exit('No valid candles. Existing snapshot preserved.')
        target.write_text(page(True),encoding='utf8')
        print(target)
    else:
        with ThreadingHTTPServer(('127.0.0.1',a.port),Handler) as server:
            print('Edge Desk · http://127.0.0.1:'+str(a.port),flush=True)
            run_jobs(a)
            try: server.serve_forever()
            except KeyboardInterrupt: pass


if __name__ == "__main__":
    main()
