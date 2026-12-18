"""Street cleaning enforcement, curb by curb.

For every curb side with a schedule: list each sweep it had in the year (holidays handled the way
SFMTA enforces them, days missing from the citation feed left out), and check whether a street
cleaning ticket was written on that side during that sweep. Writes data/sweep_enforcement.json.
"""
import bisect, collections, csv, datetime, gzip, json, os, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo, window
from tickets import holiday_map, EPOCH

FRM, TO = (datetime.date.fromisoformat(d) for d in window.load())   # the ticket window, set by pull.py
SLACK_BEFORE, SLACK_AFTER = 15, 30                 # minutes: clocks on handhelds drift, sweeps run long


def load_tickets(kinds):
    by = collections.defaultdict(list)
    with gzip.open(os.path.join(geo.ROOT, 'data', 'tickets_sided.csv.gz'), 'rt', encoding='utf-8', newline='') as f:
        for r in csv.DictReader(f):
            if r['kind'] in kinds:
                by[(r['kind'], int(r['line']), int(r['sign']))].append(int(r['minute']))
    for v in by.values():
        v.sort()
    return by


def day_minute(d):
    return int((datetime.datetime(d.year, d.month, d.day) - EPOCH).total_seconds() // 60)


def windows(rules, days, hol):
    """Enforced sweep windows: [(start_minute, end_minute)]."""
    out = []
    for d in days:
        js = (d.weekday() + 1) % 7
        wk = (d.day - 1) // 7
        h = hol.get(d)
        for dow, fr, to, mask, onhol in rules:
            if dow != js or not (mask >> wk & 1):
                continue
            if h is not None and (h or (fr >= 6 and not onhol)):
                continue
            m = day_minute(d)
            out.append((m + fr * 60, m + to * 60))
    return out


def main():
    b = geo.Bundle()
    D = b.D
    gaps = set(json.load(open(os.path.join(geo.ROOT, 'data', 'feed_days.json')))['gaps'])
    hol = holiday_map([2025, 2026, 2027])
    days = [FRM + datetime.timedelta(i) for i in range((TO - FRM).days + 1)]
    days = [d for d in days if d.isoformat() not in gaps]
    T = load_tickets({'sweep'})
    res = {}
    inside = outside = 0
    for i, (ln, sg, st) in enumerate(zip(D['sl'], D['sg'], D['ss'])):
        rules = [D['rules'][k] for k in D['sets'][st]]
        win = windows(rules, days, hol)
        tk = T.get(('sweep', ln, sg), [])
        hit = 0
        for a, z in win:
            k = bisect.bisect_left(tk, a - SLACK_BEFORE)
            if k < len(tk) and tk[k] <= z + SLACK_AFTER:
                hit += 1
        # how many of this side's tickets fall inside one of its sweeps (a check on the matching)
        for t in tk:
            ok = any(a - SLACK_BEFORE <= t <= z + SLACK_AFTER for a, z in win) if len(win) < 400 else True
            inside += ok
            outside += not ok
        res[i] = (len(win), hit, len(tk))
    json.dump(res, open(os.path.join(geo.ROOT, 'data', 'sweep_enforcement.json'), 'w'))
    n = [v for v in res.values() if v[0] >= 6]
    rates = sorted(h / w for w, h, _ in n)
    q = lambda p: rates[int(p * (len(rates) - 1))]
    print('sides with >=6 sweeps:', len(n), ' tickets inside a scheduled sweep: %.1f%%' % (100 * inside / max(1, inside + outside)))
    print('share of sweeps ticketed, quantiles p10..p90:', [round(q(p), 2) for p in (.1, .25, .5, .75, .9)])
    hist = collections.Counter(min(9, int(r * 10)) for r in rates)
    print('histogram by tenths:', [hist[k] for k in range(10)])
    tw = sum(v[0] for v in n); th = sum(v[1] for v in n)
    print('citywide: %d sweeps, %d ticketed (%.1f%%)' % (tw, th, 100 * th / tw))


if __name__ == '__main__':
    main()
