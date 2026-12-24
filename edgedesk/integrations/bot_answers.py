"""Read-only personal bot replies. Parse locally and send only ticker + period to NSE."""
from datetime import datetime, timedelta
import re
from statistics import fmean

from edgedesk.market import nse_mcp as nse


HELP = """Edge Desk • NSE research
English ya Hinglish mein poochho
• Aaj market kaisa hai?
• Top 5 gainers / losers
• INFY ka 3 mahine ka trend aur volume
• 5 saal ka RELIANCE split aur bonus dikhao
• /stock M&M 1y
• /calls — research signals
1, 3, 6 months ya 1, 3, 5 years. Ek baar mein ek NSE ticker.
Share prices daily close hain. Movers delayed hain. Koi order place nahi hota."""
UNKNOWN = "Ek NSE ticker likho, jaise /stock INFY 3m. Market ke liye /movers, signals ke liye /calls, examples ke liye /help."
UNAVAILABLE = "NSE data abhi nahi mila. Thodi der baad dobara try karo."
PERIOD = re.compile(r'\b(\d+)\s*(months?|mos?|m|mahine|mahina|mahino|mahiney|mehine|years?|yrs?|y|saal|sal|saalon)\b')
CALLS = re.compile(r'\b(calls?|signals?|setups?|trading ideas?|watchlist)\b')
MARKET = re.compile(r'\b(movers?|gainers?|losers?|loosers?|market|bazaar|bazar|saaransh|saransh|summary|moves|halchal|tezi|mandi)\b|\b(stocks|shares|sabse)\b.*\bmoved?\b')
WHY = re.compile(r'\b(kyu[nm]?|kyon|why|reason|wajah|vajah)\b')
ACTIONS = re.compile(r'\b(bonus(?:es)?|splits?|dividends?|actions?)\b')
ALIASES = {
    'HDFC BANK': 'HDFCBANK', 'ICICI BANK': 'ICICIBANK', 'STATE BANK OF INDIA': 'SBIN',
    'RELIANCE INDUSTRIES': 'RELIANCE', 'RELIANCE INDS': 'RELIANCE', 'RIL': 'RELIANCE',
    'INFOSYS': 'INFY', 'SBI': 'SBIN', 'TATA CONSULTANCY SERVICES': 'TCS',
}
STOP = set("""PRICE DAAM BHAV BHAAV KIMAT KEEMAT RATE SHARE SHARES STOCK STOCKS EQUITY NSE EQ
    KA KI KE KO KAISA KAISI KYA HAI HAIN HUA HUI RAHI RAHA THA AUR YA BHI KAR KARKE KRO
    MUJHE DE DO DIKHAO DIKHA BATAO BTAO BATA BTA KITNA KITNI KITNE AAJ AJ KAL ABHI TAK
    ME MEIN MAI PE PAR SE DATA DEKH DEKHO PICHLE PICHHLE PICHHLE PICHLA PICHLEY
    OPEN CLOSE CLOSING TRADE LTP HIGH LOW VOL VOLUME TREND ACTION ACTIONS SPLIT SPLITS BONUS
    BONUSES DIVIDENDS DIVIDEND CORPORATE HISTORY LATEST REPORT PAST LAST HISTORICAL LIVE DAILY
    EOD CHART STATUS CHECK ANALYSIS ANALYSE ANALYZE UPDATE SHOW TELL AND THE OF WITH FOR TODAY
    FROM HOW IS DID PERFORM WHAT WAS HAS PLEASE PLS MY IN AT ON WHY REASON KYUN KYU KYON
    MOVED MOVE BADHA GIRA BADH GIR UP DOWN QUOTE KAREIN KARO DETAILS""".split())
SYM = re.compile(r'[A-Z0-9][A-Z0-9.&-]{0,29}')


def _bounded(lines):
    """Don't cut an action in half or overwhelm a WhatsApp text template."""
    out = ''
    for line in lines:
        if len(out) + len(line) > 960:
            return out + '\nBaaki details Edge Desk mein dekho.'
        out += ('\n' if out else '') + line
    return out


def _movers(snapshot, question='', automatic=False):
    stamp = snapshot.get('stamp')
    rows = snapshot.get('rows') or []
    if not stamp or not rows:
        return '' if automatic else UNAVAILABLE
    dt = datetime.fromisoformat(stamp)
    if dt.tzinfo is None:
        return '' if automatic else UNAVAILABLE
    dt = dt.astimezone(nse.IST)
    now = nse.now()
    mixed = any(row.get('stamp', stamp) != stamp for row in rows)
    stale = dt.date() != now.date() or not timedelta(0) <= now - dt <= timedelta(minutes=20)
    if automatic and (stale or mixed or snapshot.get('errors') or now.weekday() >= 5):
        return ''
    if dt > now + timedelta(minutes=1):
        return '' if automatic else UNAVAILABLE
    lines = [f"NSE EQ • {dt:%d %b %Y %H:%M} IST • delayed"]
    if stale:
        lines.append("Purana snapshot hai. Timestamp check karo.")
    if mixed or snapshot.get('errors'):
        lines.append("Kuch data missing hai ya timestamps alag hain.")
    count = re.search(r'\btop\s*(\d{1,2})\b', question)
    n = min(10, max(1, int(count[1]))) if count else 3
    plus = bool(re.search(r'\b(gainers?|tezi)\b', question))
    minus = bool(re.search(r'\b(lo+sers?|mandi)\b', question))
    for label, sign, show in [('Gainers', 1, plus or not minus), ('Losers', -1, minus or not plus)]:
        if not show:
            continue
        side = sorted((r for r in rows if r['change'] * sign > 0),
                      key=lambda r: abs(r['change']), reverse=True)
        if not side and automatic:
            return ''
        entries = [f"{r['symbol']} {r['change']:+.2f}% (₹{r['price']:,.2f})" for r in side[:n]]
        lines.append(label + ' • ' + (', '.join(entries) if entries else 'data nahi mila'))
    if WHY.search(question):
        lines.append("Sirf price se wajah confirm nahi hoti. NSE filings aur company news check karo.")
    return _bounded(lines)


def market_update(snapshot=None):
    """Scheduled summary. Empty means skip delivery, never send a stale/failure alert."""
    try:
        return _movers(nse.movers() if snapshot is None else snapshot, automatic=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, nse.FeedError):
        return ''


def _stock(symbol, months, question):
    data = nse.research(symbol, months)
    bars = data.get('bars') or []
    if not bars or data.get('symbol') != symbol:
        return f"{symbol} ka NSE EQ data nahi mila. Ticker check karo ya thodi der baad retry karo. Example /stock INFY 3m"
    last = bars[-1]
    lines = [f"{symbol} • NSE Bhavcopy • daily close, live nahi",
             f"{bars[0][0]} se {last[0]} tak • {len(bars)} sessions",
             f"Close ₹{last[4]:,.2f} • Volume {last[5]:,} shares"]
    if data.get('errors'):
        lines.append("History ya corporate actions incomplete ho sakte hain. Dobara check karo.")
    if data.get('excluded'):
        lines.append(f"{len(data['excluded'])} dates par EQ record nahi tha.")
    if len(bars) >= 20:
        days = 50 if len(bars) >= 50 else 20
        avg = fmean(r[4] for r in bars[-days:])
        side = 'upar' if last[4] > avg else 'neeche' if last[4] < avg else 'barabar'
        lines.append(f"Trend • {days} closes ka average ₹{avg:,.2f}. Last close {side} hai.")
    else:
        lines.append("Trend ke liye kam se kam 20 closes chahiye.")
    if len(bars) >= 21:
        vol = fmean(r[5] for r in bars[-21:-1])
        if vol > 0:
            lines.append(f"Volume pichhle 20 sessions ke average ka {last[5]/vol:.2f}× hai.")
    lines.append("Prices raw hain. Split, bonus ya demerger trend badal sakte hain.")
    if WHY.search(question):
        lines.append("Move ka reason confirm karne ke liye filings aur news check karo.")
    actions = list(data.get('actions') or [])
    if actions:
        # Prioritise structural changes over a long series of cash dividends.
        actions.sort(key=lambda a: bool(re.search('dividend', a['type'], re.I)))
        lines.append(f"Corporate actions • {len(actions)} records")
        for a in actions:
            detail = ' '.join(str(a.get('detail') or a['type']).split())[:120]
            lines.append(f"{a['date']} • {detail}")
    elif ACTIONS.search(question) and not data.get('errors'):
        lines.append("Is period mein corporate actions ka record nahi mila.")
    return _bounded(lines)


def answer(text, calls=None):
    """Reply to one authorised text. No messaging, free-form model or order access."""
    if not isinstance(text, str) or len(text) > 260:
        return UNKNOWN
    text = re.sub(r'^/(\w+)(?:@\w+)?\b', r'\1', text.strip())
    if '..' in text or '://' in text or '@' in text or '\\' in text:
        return UNKNOWN
    q = ' '.join(text.lower().split())
    if q in ('', 'hi', 'hello', 'start', 'help', 'namaste', 'menu', 'madad'):
        return HELP
    try:
        if CALLS.search(q):
            result = calls() if calls else ''
            return str(result)[:1100] if result else 'Abhi koi research signal nahi mila. /movers ya /help try karo.'
        if MARKET.search(q) or q in ('update','aaj ka update','aaj ka haal'):
            return _movers(nse.movers(), q)
        terms = PERIOD.findall(q)
        months = 60 if ACTIONS.search(q) else 3
        if terms:
            count, unit = terms[0]
            months = int(count) * (12 if unit.startswith(('y','s')) else 1)
        if len(terms)>1 or months not in nse.MONTHS or re.search(r'\b\d+\s*(din|days?|weeks?|hafte)\b',q):
            return "Period ke liye 1, 3, 6 months ya 1, 3, 5 years chuno. Example /stock INFY 1y"
        phrase = PERIOD.sub(' ', q).upper().replace('NSE:', ' ')
        for name, ticker in ALIASES.items():
            phrase = re.sub(r'\b'+re.escape(name)+r'\b',ticker,phrase)
        words = [w.strip('.') for w in re.split(r'[\s,?!/():]+',phrase) if w.strip('.')]
        symbols = set(words) - STOP
        if len(symbols)!=1:
            return UNKNOWN
        symbol = symbols.pop()
        if not SYM.fullmatch(symbol) or not re.search('[A-Z]', symbol):
            return UNKNOWN
        return _stock(symbol, months, q)
    except (nse.FeedError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return UNAVAILABLE
