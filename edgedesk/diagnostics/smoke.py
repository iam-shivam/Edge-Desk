"""Run the scanner and mocked delivery checks without making network calls."""
from edgedesk.analytics import desk as d
from unittest.mock import patch
from datetime import datetime
import json


def main():
    t=datetime(2026,12,23,11,0,tzinfo=d.IST)
    bars=d.fetch('demo','INFY',t)
    r,_=d.analyse(bars,10)
    assert r['groups']['Qualified'][0]>0
    assert all(len(b)==6 for b in bars)
    a=[['2026-12-23T10:55:00+0530',100,101,99,100,123],['2026-12-23T11:00:00+0530',100,101,99,100,123]]
    with patch('edgedesk.market.research.subprocess.check_output',return_value=json.dumps({'candles':a})):
        assert len(d.fetch('kite','INFY',t))==1
    r.update(stamp=t.isoformat(),passed=True)
    assert not d.fresh(r,t+d.STEP)
    assert not d.fresh(r,t-d.STEP)
    with patch('edgedesk.analytics.desk.now',return_value=t),patch('edgedesk.analytics.desk.send') as send:
        db=d.sqlite3.connect(':memory:')
        db.execute('create table events(id text primary key,status text)')
        for ch in ['telegram','whatsapp']*2: d.alert(db,'INFY',r,ch)
        assert send.call_count==2
        r.update(passed=False)
        d.alert(db,'TCS',r,'telegram')
        assert send.call_count==2
    print('Offline checks passed. No messages sent.')


if __name__ == "__main__":
    main()
