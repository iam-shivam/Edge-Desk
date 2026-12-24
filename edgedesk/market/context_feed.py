"""Read-only, best-effort context feeds. No indicator here is an order trigger.

Use collect() at intervals >= 5 min. All timestamps are ISO-8601 India time.
The Yahoo chart endpoint is unofficial and can be rate-limited or delayed.
Only source-provided daily percent changes are shown. The chart-level
'previous close' field can refer to the start of an entire historical range.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import json
import math
import re
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

IST = timezone(timedelta(hours=5, minutes=30))
MAX_BYTES = 4 * 1024 * 1024
MARKETS = {
    'DXY': 'DX-Y.NYB', 'USDINR': 'INR=X', 'WTI crude': 'CL=F', 'Gold': 'GC=F',
    'S&P 500': '^GSPC', 'Nasdaq': '^IXIC', 'Nikkei 225': '^N225', 'Hang Seng': '^HSI',
    'FTSE 100': '^FTSE', 'US VIX': '^VIX',
}
NSE = 'https://nsearchives.nseindia.com/content/RSS/'
NEWS = {
    'Announcements': ('NSE', NSE + 'Online_announcements.xml'),
    'Earnings': ('NSE', NSE + 'Integrated_Filing_Financials.xml'),
    'India policy': ('RBI', 'https://rbi.org.in/pressreleases_rss.xml'),
    'Global policy': ('Federal Reserve', 'https://www.federalreserve.gov/feeds/press_all.xml'),
}
LINK_DOMAINS = {'RBI': ('rbi.org.in',), 'NSE': ('nseindia.in', 'nseindia.com'),
                'Federal Reserve': ('federalreserve.gov',)}


def _read(url):
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
    with urlopen(req, timeout=8) as resp:
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('oversized feed')
    return data


def _num(value):
    x = float(str(value).replace(',', '').rstrip('%'))
    if not math.isfinite(x):
        raise ValueError('nonfinite quote')
    return round(x, 4)


def _quote(symbol):
    if symbol == 'GIFT Nifty':
        return _gift()
    ticker = MARKETS[symbol]
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe="")}?interval=1d&range=5d'
    data = json.loads(_read(url))['chart']['result'][0]
    meta = data['meta']
    if meta['symbol'] != ticker:
        raise ValueError('symbol mismatch')
    stamp = datetime.fromtimestamp(meta['regularMarketTime'], IST)
    pct = meta.get('regularMarketChangePercent')
    return dict(symbol=symbol, price=_num(meta['regularMarketPrice']),
                change=None if pct is None else _num(pct), stamp=stamp.isoformat(),
                source='Yahoo Finance', ticker=ticker, currency=meta.get('currency'))


def _plain(text):
    return ' '.join(re.sub(r'<[^>]*>', ' ', unescape(text or '')).split())[:280]


def _link(raw, source):
    url = urlsplit((raw or '').strip())
    if url.scheme not in ('https', 'http') or url.username or url.password or url.port:
        return ''
    host = url.hostname or ''
    if not any(host == d or host.endswith('.' + d) for d in LINK_DOMAINS[source]):
        return ''
    if re.search(r'["<>\\\x00-\x20]', raw):
        return ''
    return urlunsplit(('https', host, url.path, url.query, ''))


def _date(value):
    for fmt in ('%d-%b-%Y %H:%M:%S', '%d-%b-%Y %H:%M', '%d %b %Y', '%b %d, %Y'):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=IST)
        except ValueError:
            pass
    dt = parsedate_to_datetime(value)
    return dt.astimezone(IST) if dt.tzinfo else dt.replace(tzinfo=IST)


def _gift():
    d = json.loads(_read('https://www.nseindia.in/api/marketStatus'))['giftnifty']
    if d['SYMBOL'] != 'NIFTY' or d['INSTRUMENTTYPE'] != 'FUTIDX':
        raise ValueError('unexpected futures contract')
    return dict(symbol='GIFT Nifty', price=_num(d['LASTPRICE']), change=_num(d['PERCHANGE']),
                expiry=d['EXPIRYDATE'], source='NSE', stamp=_date(d['TIMESTMP']).isoformat())


def _rss(category):
    source, url = NEWS[category]
    raw = _read(url)
    if b'<!DOCTYPE' in raw.upper() or b'\x00' in raw:
        raise ValueError('unexpected XML')
    articles, seen = [], set()
    for item in ElementTree.fromstring(raw).findall('./channel/item'):
        try:
            link = _link(item.findtext('link'), source)
            title = _plain(item.findtext('title'))
            if not title or not link:
                continue
            stamp = _date((item.findtext('pubDate') or '').strip()).isoformat()
            if source == 'NSE':
                desc = _plain(item.findtext('description'))
                if '|SUBJECT:' in desc:
                    title += ' · ' + desc.rsplit('|SUBJECT:', 1)[1].strip()
                elif category == 'Earnings':
                    title += ' · ' + ('Revised financial filing' if '|Revision|' in desc else 'Financial filing')
            if title in seen:
                continue
            seen.add(title)
            articles.append(dict(source=source, category=category, title=title[:300], url=link, stamp=stamp))
        except (ValueError, TypeError, OverflowError):
            continue
        if len(articles) >= 5:
            break
    if not articles:
        raise ValueError('no dated articles')
    return articles


def collect():
    """Fetch independent fixed public endpoints. Never substitute synthetic data."""
    markets, news, errors = [], [], []
    with ThreadPoolExecutor(max_workers=5) as pool:
        feeds = {key: pool.submit(_rss, key) for key in NEWS}
        quotes = {key: pool.submit(_quote, key) for key in ('GIFT Nifty', *MARKETS)}
        for symbol, fut in quotes.items():
            try:
                markets.append(fut.result())
            except Exception as exc:
                errors.append(f'{symbol} unavailable ({type(exc).__name__})')
                markets.append(dict(symbol=symbol, price=None, change=None, stamp=''))
        for category, fut in feeds.items():
            try:
                news.extend(fut.result())
            except Exception as exc:
                errors.append(f'{category} unavailable ({type(exc).__name__})')
    news.sort(key=lambda row: row['stamp'], reverse=True)
    return dict(markets=markets, news=news, errors=errors)


def demo():
    """No network access. Synthetic values only."""
    stamp = '2025-02-14T15:30:00+05:30'
    values = [23300, 104.22, 86.55, 72.04, 2821, 6100, 20100, 39120, 21005, 8510, 15.8]
    moves = [0.2, 0.31, -0.05, -1.18, 0.5, -0.67, -0.74, 0.96, -0.17, 0.15, 2.31]
    markets = [dict(symbol=s, price=p, change=c, stamp=stamp, source='Simulation')
               for s, p, c in zip(('GIFT Nifty', *MARKETS), values, moves, strict=True)]
    news = [dict(title='Sample · ' + title, category=cat, url=url, source='Simulation', stamp=stamp)
            for (cat, (_, url)), title in zip(NEWS.items(), [
                'Company disclosure', 'Quarterly results filing',
                'Liquidity auction notice', 'Policy meeting minutes'], strict=True)]
    return dict(markets=markets, news=news, errors=[])
