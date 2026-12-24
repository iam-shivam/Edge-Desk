"""Daily, long-only research on consistently adjusted prices, separate from signals.

Choose fixed parameters before inspection. Results are descriptive, no model
selection. All strategies share the same dates, timing and cash convention.
"""
from math import isfinite
from statistics import fmean, pstdev
from edgedesk.analytics.lab import _bars

FAST = (10, 20, 40)
SLOW = (50, 100, 150)
WARMUP = max(SLOW)

def sma_flags(closes,fast=20,slow=50):
    """Regime at each close, including that close. Tradable next open at earliest."""
    if not 0 < fast < slow:
        raise ValueError('Expected 0 < fast < slow')
    return [i>=slow and fmean(closes[i-fast:i]) > fmean(closes[i-slow:i])
            for i in range(1,len(closes)+1)]

def momentum_flags(closes):
    return [i>=63 and price>closes[i-63] for i,price in enumerate(closes)]

def reversion_flags(closes):
    active=False
    out=[]
    for end,price in enumerate(closes,1):
        if end>=20:
            prices=closes[end-20:end]
            mean=fmean(prices)
            if price>=mean:
                active=False
            elif not active and price<mean-1.5*pstdev(prices):
                active=True
        out.append(active)
    return out

def run(rows,flags,start,cost,detail=True):
    """Use yesterday's desired state at today's open. Force final exit at close."""
    if start<1 or start>=len(rows) or len(flags)!=len(rows) or not 0<=cost<10000:
        raise ValueError('Invalid date window or cost')
    fee=cost/20000
    balance=peak=1.0
    qty=exposure=dd=0
    pnl,marks,trades=[],[],[]
    for i in range(start,len(rows)):
        t,o,_,_,c=rows[i][:5]
        day=t.date().isoformat()
        if qty and not flags[i-1]:
            gross=qty*o*(1-fee)
            trade=100*(gross/balance-1)
            pnl.append(trade)
            trades.append([entered,day,round(entry,2),round(o,2),round(trade,2),'Open'])
            balance,qty=gross,0
        if not qty and flags[i-1]:
            entry,entered=o,day
            qty=balance/(o*(1+fee))
        exposure+=bool(qty)
        if qty and i==len(rows)-1:
            gross=qty*c*(1-fee)
            trade=100*(gross/balance-1)
            pnl.append(trade)
            trades.append([entered,day,round(entry,2),round(c,2),round(trade,2),'Final close'])
            balance,qty=gross,0
        equity=qty*c if qty else balance
        if not isfinite(equity): raise ValueError('Nonfinite equity')
        peak=max(peak,equity)
        dd=max(dd,1-equity/peak)
        if detail: marks.append(round(100*equity,3))
    out=dict(net=round(100*(balance-1),2),dd=round(100*dd,2),count=len(pnl),
             exposure=round(100*exposure/(len(rows)-start),1),
             win=round(100*sum(x>0 for x in pnl)/len(pnl),1) if pnl else None)
    if detail: out.update(curve=marks,trades=trades[::-1])
    return out

def compare(bars,cost=10):
    rows=_bars(bars,daily=True)
    if len(rows)<WARMUP+252:
        return {'note':'At least 402 completed sessions required for this comparison.','windows':{}}
    closes=[b[4] for b in rows]
    grid={(fast,slow):sma_flags(closes,fast,slow) for fast in FAST for slow in SLOW}
    signals={'SMA 20 / 50':grid[20,50], '63-day momentum':momentum_flags(closes),
             'Mean reversion':reversion_flags(closes),'Buy & hold':[True]*len(rows)}
    out={'windows':{},'fast':FAST,'slow':SLOW,'cost':cost}
    for size in (252,756):
        start=len(rows)-size
        if start<WARMUP: continue
        models={}
        for name,flags in signals.items():
            m=run(rows,flags,start,cost)
            m['stress']=run(rows,flags,start,min(9999,cost+20),False)['net']
            models[name]=m
        out['windows'][str(size)]=dict(first=rows[start][0].date().isoformat(),
            last=rows[-1][0].date().isoformat(),models=models,
            grid=[[run(rows,grid[f,s],start,cost,False)['net'] for s in SLOW] for f in FAST])
    return out
