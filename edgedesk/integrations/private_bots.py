"""Owner-only NSE messaging. Poll providers outbound, no public HTTP listener.

No broker session, webhook, hosted LLM or order paths are used here. The
database stores only opaque routing keys, update IDs, consent and delivery state.
"""
import base64
import hashlib
import http.client
import json
import os
import re
import sqlite3
import threading
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode

from edgedesk.paths import ROOT
from edgedesk.market.research import now
from edgedesk.integrations import bot_answers
from edgedesk.integrations import nse_calls

DB_PATH = ROOT / 'local' / 'private_bots.sqlite3'
SLOTS = ('09:35','12:30','15:20','18:15')
STOP = {'stop','stopall','unsubscribe','cancel','end','quit','off','updates off','band karo','updates band karo','opt out','revoke'}
START = {'subscribe','updates on','alerts on','updates chalu karo'}
KEYS = {'telegram':('TG_TOKEN','TG_CHAT'),'whatsapp':('TW_SID','TW_TOKEN','WA_FROM','WA_TO')}
SCHEDULE_TEXT = '09:35, 12:30, 15:20 IST movers + 18:15 daily breakout review (weekdays).'
EXAMPLES=('/help','5 saal ka RELIANCE trend volume aur split bonus history dikhao',
          'Aaj kin stocks mein sabse bada move ho raha hai aur kyun?','/calls')
OPT_OUT = ' STOP = alerts band.'

class ProviderError(Exception):
    """Use short static descriptions, never include a credential or response body."""

def validate_config(ch, updates=False):
    e = os.environ
    for k in KEYS[ch]:
        if not e.get(k): raise ValueError('Missing '+k)
    if ch=='telegram':
        if not re.fullmatch(r'[1-9][0-9]{0,18}',e['TG_CHAT']):
            raise ValueError('TG_CHAT must be your numeric private chat ID')
        if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+',e['TG_TOKEN']):
            raise ValueError('Check TG_TOKEN')
    else:
        if not re.fullmatch(r'AC[0-9a-fA-F]{32}',e['TW_SID']):
            raise ValueError('Check TW_SID')
        if e['WA_FROM']==e['WA_TO'] or any(not re.fullmatch(r'\+[1-9]\d{6,14}',e[k]) for k in ('WA_FROM','WA_TO')):
            raise ValueError('Use two different international WhatsApp numbers with +')
        if updates and not re.fullmatch('HX[0-9a-fA-F]{32}',e.get('WA_TEMPLATE','')):
            raise ValueError('Set WA_TEMPLATE to the approved one-variable Content SID')

def exchange(host,path,fields,auth=None,read=False):
    """POST or filtered GET on provider hosts only. No redirects."""
    headers={'Accept':'application/json'}
    if auth: headers['Authorization']='Basic '+base64.b64encode(auth.encode()).decode()
    data=urlencode(fields)
    if read: path+='?'+data
    else: headers['Content-Type']='application/x-www-form-urlencoded'
    conn=http.client.HTTPSConnection(host,timeout=32)
    try:
        conn.request('GET' if read else 'POST',path,None if read else data.encode(),headers)
        with conn.getresponse() as r:
            if r.status not in (200,201):
                raise ProviderError('Provider HTTP '+str(r.status))
            raw=r.read(2_000_001)
            if len(raw)>2_000_000: raise ProviderError('Response too large')
            return json.loads(raw)
    finally:
        conn.close()

def tg(method,fields):
    result=exchange('api.telegram.org','/bot'+os.environ['TG_TOKEN']+'/'+method,fields)
    if not result.get('ok'): raise ProviderError('Telegram rejected request')
    return result['result']

def tw(fields,read=False):
    sid=os.environ['TW_SID']
    return exchange('api.twilio.com','/2010-04-01/Accounts/'+sid+'/Messages.json',
                    fields,sid+':'+os.environ['TW_TOKEN'],read)

def telegram_updates(offset):
    body={'timeout':18,'limit':50,'allowed_updates':json.dumps(['message'])}
    if offset: body['offset']=offset
    result=tg('getUpdates',body)
    owner=os.environ['TG_CHAT']
    for u in result:
        ident=int(u['update_id'])
        msg=u.get('message') or {}
        chat=msg.get('chat') or {}
        sender=msg.get('from') or {}
        private=(chat.get('type')=='private' and str(chat.get('id'))==owner
                 and str(sender.get('id'))==owner and not sender.get('is_bot'))
        yield ident,msg.get('date',0),msg.get('text','') if private else ''

def whatsapp_updates():
    sender,owner=('whatsapp:'+os.environ[k] for k in ('WA_FROM','WA_TO'))
    page=tw({'From':owner,'To':sender,'PageSize':50},read=True)
    for m in reversed(page['messages']):
        if (m.get('from')!=owner or m.get('to')!=sender or m.get('direction')!='inbound'
                or m.get('status')!='received' or not m.get('sid')): continue
        try: sent=parsedate_to_datetime(m.get('date_sent') or m['date_created']).timestamp()
        except (KeyError,ValueError,TypeError): continue
        yield m['sid'],sent,m.get('body') or ''

def send(channel,text,scheduled=False):
    if channel=='telegram':
        tg('sendMessage',{'chat_id':os.environ['TG_CHAT'],'text':text[:3800],
                          'link_preview_options':'{"is_disabled":true}'})
    else:
        fields={'From':'whatsapp:'+os.environ['WA_FROM'],'To':'whatsapp:'+os.environ['WA_TO']}
        if scheduled:
            clean=' '.join(text.split())
            if len(clean)>900: raise ProviderError('Template summary exceeds 900 characters')
            fields.update(ContentSid=os.environ['WA_TEMPLATE'],ContentVariables=json.dumps({'1':clean}))
        else:
            fields['Body']=text[:1450]
        result=tw(fields)
        if not result.get('sid') or result.get('error_code') or result.get('status') in ('failed','undelivered'):
            raise ProviderError('WhatsApp submission rejected')

def identity(channel):
    if channel=='telegram':
        route=[os.environ['TG_TOKEN'].split(':')[0],os.environ['TG_CHAT']]
    else:
        route=[os.environ[k] for k in ('TW_SID','WA_FROM','WA_TO')]
    return hashlib.sha256('|'.join([channel]+route).encode()).hexdigest()

def connect(path=DB_PATH):
    path.parent.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(path,timeout=10)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS owners (
          route TEXT PRIMARY KEY, cursor INTEGER DEFAULT 0, subscribed INTEGER DEFAULT 0,
          changed INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS attempts (
          route TEXT, event TEXT, kind TEXT, status TEXT, created INTEGER,
          PRIMARY KEY(route,event));
    """)
    return db

def slot(t):
    if t.weekday()>=5: return None
    for at in SLOTS:
        age=t.hour*60+t.minute-int(at[:2])*60-int(at[3:])
        if 0<=age<(60 if at==SLOTS[-1] else 10):
            return at
    return None

def command(text):
    return ' '.join(text.strip().lstrip('/').lower().split())

def reply(text):
    """Local-only preview. Trade calls are always a dated screen of completed EOD bars."""
    cmd=command(text)
    if cmd in START|STOP|{'status'}:
        return 'Schedules are managed only in your own bot chat. /subscribe, /status, STOP.'
    ans=bot_answers.answer(text,calls=lambda:nse_calls.scan()['text'])
    if cmd in ('start','help','hi','hello','namaste','menu','madad'):
        return ans+'\n'+SCHEDULE_TEXT+' /subscribe = updates on. /status = check.'+OPT_OUT
    return ans

class OwnerBot:
    """One serial worker per channel. No unsupervised replies to other senders."""
    def __init__(self,db,channel,enabled,publish=lambda *args:None):
        self.db=db
        self.channel=channel
        self.route=identity(channel)
        self.enabled=enabled
        self.publish=publish
        self.retry_at=0
        self.retry_slot=None
        with db:
            db.execute('INSERT OR IGNORE INTO owners(route) VALUES (?)',(self.route,))
            # Disabling a schedule in the local wizard revokes previous chat opt-in.
            if not enabled:
                db.execute('UPDATE owners SET subscribed=0 WHERE route=?',(self.route,))
            db.execute('DELETE FROM attempts WHERE created<?',(int(time.time())-31*86400,))

    def state(self):
        return self.db.execute('SELECT cursor,subscribed,changed FROM owners WHERE route=?',(self.route,)).fetchone()

    def health(self,status):
        latest=self.db.execute('SELECT kind,status,created FROM attempts WHERE route=? ORDER BY rowid DESC LIMIT 1',
                               (self.route,)).fetchone()
        self.publish(self.channel,dict(status=status,at=now().isoformat(timespec='seconds'),
                         scheduled=self.enabled,subscribed=bool(self.state()[1]),
                         latest=latest[0]+' · '+latest[1] if latest else 'No attempts'))

    def claim(self,key,kind):
        with self.db:
            return self.db.execute('INSERT OR IGNORE INTO attempts VALUES(?,?,?,?,?)',
                (self.route,key,kind,'pending',int(time.time()))).rowcount==1

    def finish(self,key,status):
        with self.db:
            self.db.execute('UPDATE attempts SET status=? WHERE route=? AND event=?',(status,self.route,key))

    def deliver(self,key,text,scheduled=False):
        try:
            send(self.channel,text,scheduled=scheduled)
        except Exception:
            # Unknown acceptance must not cause automatic duplicate notifications.
            self.finish(key,'unconfirmed')
            return False
        self.finish(key,'accepted')
        return True

    def process(self,ident,sent,text):
        if not isinstance(text,str) or not text.strip(): return
        age=time.time()-sent
        cmd=command(text)
        if age < -30 or (age>600 and cmd not in STOP): return
        key='query:'+str(ident)
        if not self.claim(key,'reply'): return
        if cmd in STOP:
            with self.db:
                self.db.execute('UPDATE owners SET subscribed=0,changed=? WHERE route=? AND changed<=?',
                                (int(sent),self.route,int(sent)))
            if age>600:
                self.finish(key,'older stop processed')
                return
            answer='Edge Desk NSE updates band hain. Dobara shuru karne ke liye /subscribe.'
        elif cmd in START:
            if self.enabled:
                with self.db:
                    self.db.execute('UPDATE owners SET subscribed=1,changed=? WHERE route=? AND changed<=?',
                                    (int(sent),self.route,int(sent)))
                answer='Edge Desk NSE updates on. '+SCHEDULE_TEXT+OPT_OUT
            else:
                answer='Personal updates ke liye Configure.cmd mein scheduled NSE updates enable karo, restart karo, phir /subscribe bhejo.'
        elif cmd=='status':
            answer='Edge Desk NSE alerts '+('on' if self.enabled and self.state()[1] else 'off')+'. '+SCHEDULE_TEXT+OPT_OUT
        else:
            try: answer=reply(text)
            except Exception: answer='NSE response abhi nahi mila. Thodi der baad retry karo.'
        self.deliver(key,answer)

    def inbound(self):
        if self.channel=='telegram':
            for ident,sent,text in telegram_updates(self.state()[0]):
                self.process(ident,sent,text)
                with self.db:
                    self.db.execute('UPDATE owners SET cursor=? WHERE route=?',(ident+1,self.route))
        else:
            for item in whatsapp_updates(): self.process(*item)

    def scheduled(self):
        t=now()
        target=slot(t)
        if not target or not self.enabled or not self.state()[1]: return
        day=t.date().isoformat()
        key=day+' '+target
        if self.retry_slot==key and time.monotonic()<self.retry_at: return
        if self.db.execute('SELECT 1 FROM attempts WHERE route=? AND event=?',(self.route,key)).fetchone():
            return
        self.retry_slot=key
        self.retry_at=time.monotonic()+ (600 if target==SLOTS[-1] else 90)
        if target==SLOTS[-1]:
            result=nse_calls.scan()
            if result['date']!=day or not result['coverage']: return
            # Give missing publications time to arrive before a partial report.
            if result['coverage']<len(nse_calls.SYMS) and (t.hour,t.minute)<(18,45): return
            text=result['text']
        else:
            text=bot_answers.market_update()
        if not text or slot(now())!=target or now().date()!=t.date() or not self.state()[1]: return
        if self.claim(key,'daily scan' if target==SLOTS[-1] else 'movers'):
            self.deliver(key,'Edge Desk | '+text+OPT_OUT,scheduled=True)

    def run(self):
        wait=5
        while True:
            try:
                self.inbound()
                self.scheduled()
                self.health('Polling')
                wait=5
                time.sleep(30 if self.channel=='whatsapp' else 1)
            except Exception as err:
                self.health(str(err) if isinstance(err,ProviderError) else 'Check connection or credentials')
                time.sleep(wait)
                wait=min(180,wait*2)

def serve(channel,updates,publish):
    while True:
        try:
            db=connect()
            try: OwnerBot(db,channel,updates,publish).run()
            finally: db.close()
        except Exception:
            publish(channel,dict(status='Worker unavailable',at=now().isoformat(timespec='seconds'),
                                 scheduled=updates,subscribed=False,latest='Check local storage'))
            time.sleep(60)

def launch(channels,updates,publish):
    for ch in set(channels):
        threading.Thread(target=serve,args=(ch,ch in updates,publish),daemon=True,name='nse-'+ch).start()

def main():
    import sys
    if len(sys.argv)>1:
        print(reply(' '.join(sys.argv[1:])))
    else:
        print('Edge Desk • local NSE preview • no messaging. Enter /help or exit.')
        while True:
            try: text=input('> ').strip()
            except (EOFError,KeyboardInterrupt): break
            if text.lower() in ('quit','exit'): break
            if text: print(reply(text))


if __name__ == "__main__":
    main()
