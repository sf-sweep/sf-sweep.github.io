"""The 12-month ticket window every build step uses.

pull.py picks it when it pulls the citations and saves it to data/raw/WINDOW.json; tickets.py, sweepcheck.py
(and so danger.py) and assemble.py read it from there, so the window lives in one place.

By default the window is the 365 days that end LAG_DAYS before the newest full day in the city's citation feed:
the feed runs about a week behind, and its newest day or two are still filling in. Rows dated in the future
(the feed has a few typos, such as 2044) are ignored.
"""
import datetime, json, os, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, 'data', 'raw', 'WINDOW.json')
FEED = 'https://data.sf.gov/resource/ab4h-6ztd.json'
DAYS, LAG_DAYS, MIN_TICKETS = 365, 2, 100        # a day with fewer tickets than this is not counted as "in the feed"


def newest_feed_day(today=None):
    today = today or datetime.date.today()
    since = today - datetime.timedelta(60)
    q = {'$select': 'date_trunc_ymd(citation_issued_datetime) as d, count(*) as n',
         '$where': "citation_issued_datetime >= '%sT00:00:00' and citation_issued_datetime <= '%sT23:59:59.999'" % (since, today),
         '$group': 'd', '$order': 'd', '$limit': 1000}
    with urllib.request.urlopen(FEED + '?' + urllib.parse.urlencode(q), timeout=180) as r:
        rows = json.loads(r.read())
    days = [r['d'][:10] for r in rows if int(r['n']) >= MIN_TICKETS]
    if not days:
        raise SystemExit('window: no day with %d+ tickets in the last 60 days; the citation feed looks stalled' % MIN_TICKETS)
    return datetime.date.fromisoformat(max(days))


def auto(today=None):
    """(from, to) as ISO dates: DAYS days ending LAG_DAYS before the newest full day in the feed."""
    to = newest_feed_day(today) - datetime.timedelta(LAG_DAYS)
    return (to - datetime.timedelta(DAYS - 1)).isoformat(), to.isoformat()


def save(frm, to):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH, 'w', encoding='utf-8') as f:
        json.dump({'from': frm, 'to': to, 'picked': datetime.date.today().isoformat()}, f)


def load():
    """(from, to) of the last citations pull."""
    if not os.path.exists(PATH):
        raise SystemExit('window: %s is missing; run build/pull.py first' % PATH)
    w = json.load(open(PATH, encoding='utf-8'))
    return w['from'], w['to']
