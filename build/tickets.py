"""Put every ticket on a curb side and flag days missing from the city's citation feed.

Writes data/tickets_sided.csv.gz: kind, minute (SF wall clock, minutes since 1970), line, sign
(sign 0 = the side could not be told, e.g. a block-level geocode sitting on the centreline), how.
Writes data/feed_days.json: per-day totals and the days treated as gaps.
"""
import collections, csv, datetime, gzip, json, os, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo, window
from pull import VIOLATIONS

OUT = os.path.join(geo.ROOT, 'data')
EPOCH = datetime.datetime(1970, 1, 1)


def minute(s):
    d = datetime.datetime.strptime(s[:16], '%Y-%m-%dT%H:%M')
    return int((d - EPOCH).total_seconds() // 60)


def holidays(y):
    """SFMTA enforcement holidays: {date: major}. Same pattern the page uses."""
    def nth(m, dow, n):
        if n > 0:
            d = datetime.date(y, m, 1)
            return d + datetime.timedelta((dow - d.weekday()) % 7 + 7 * (n - 1))
        d = datetime.date(y + (m == 12), m % 12 + 1, 1) - datetime.timedelta(1)
        return d - datetime.timedelta((d.weekday() - dow) % 7)
    def obs(m, d):
        t = datetime.date(y, m, d)
        return t - datetime.timedelta(1) if t.weekday() == 5 else t + datetime.timedelta(1) if t.weekday() == 6 else t
    tg = nth(11, 3, 4)
    h = {obs(1, 1): True, nth(1, 0, 3): False, nth(2, 0, 3): False, nth(5, 0, -1): False, obs(6, 19): False,
         obs(7, 4): False, nth(9, 0, 1): False, nth(10, 0, 2): False, obs(11, 11): False, tg: True,
         tg + datetime.timedelta(1): False, obs(12, 25): True}
    return h


def holiday_map(years):
    out = {}
    for y in years:
        out.update(holidays(y))
    return out


def feed_gaps(frm, to):
    rows = geo.raw('daily.json.gz')
    tot = collections.Counter()
    for r in rows:
        tot[r['d'][:10]] += int(r['n'])
    hol = holiday_map(range(int(frm[:4]), int(to[:4]) + 2))
    d0, d1 = datetime.date.fromisoformat(frm), datetime.date.fromisoformat(to)
    days = [d0 + datetime.timedelta(i) for i in range((d1 - d0).days + 1)]
    med = {w: statistics.median([tot.get(d.isoformat(), 0) for d in days if d.weekday() == w and d not in hol]) for w in range(7)}
    gaps = [d.isoformat() for d in days if d not in hol and tot.get(d.isoformat(), 0) < 0.45 * med[d.weekday()]]
    return {'totals': {d.isoformat(): tot.get(d.isoformat(), 0) for d in days}, 'median_by_weekday': med, 'gaps': gaps}


def main():
    b = geo.Bundle()
    A = geo.Addresses(b, geo.raw('streets.json.gz'))
    rows = geo.raw('citations.csv.gz')
    if not any(r['violation'] == 'TRC7.2.27' for r in rows[:200000]) and os.path.exists(os.path.join(geo.RAW, 'citations_white.csv.gz')):
        rows += geo.raw('citations_white.csv.gz')
    how = collections.Counter()
    kinds = collections.Counter()
    out = gzip.open(os.path.join(OUT, 'tickets_sided.csv.gz'), 'wt', encoding='utf-8', newline='')
    w = csv.writer(out)
    w.writerow(['kind', 'minute', 'line', 'sign', 'how'])
    for r in rows:
        kind = VIOLATIONS.get(r['violation'])
        if not kind or not r['citation_issued_datetime']:
            continue
        p = geo.parse_location(r['citation_location'])
        hit = A.find(*p) if p else None
        lon = lat = None
        try:
            lon, lat = float(r['longitude']), float(r['latitude'])
        except (TypeError, ValueError):
            pass
        if hit and lon is not None:
            d, sg, f = b.where(hit[0], lon, lat)
            if d > 120:                         # the geocode is nowhere near the address match: trust neither
                hit = None
        if hit:
            line, sign, h = hit[0], hit[1], 'address'
        elif lon is not None:
            n = b.nearest(lon, lat, 30)
            if not n:
                how['unplaced'] += 1
                continue
            line, d, sg, f = n
            sign, h = (sg, 'geocode') if d > 7 else (0, 'geocode-centre')
        else:
            how['unplaced'] += 1
            continue
        how[h] += 1
        kinds[kind] += 1
        w.writerow([kind, minute(r['citation_issued_datetime']), line, sign, h])
    out.close()
    gaps = feed_gaps(*window.load())
    json.dump(gaps, open(os.path.join(OUT, 'feed_days.json'), 'w'), indent=0)
    print('placed', dict(how), 'by kind', dict(kinds))
    print('feed gaps', gaps['gaps'])


if __name__ == '__main__':
    main()
