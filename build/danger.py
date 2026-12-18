"""Ticket danger: how hard each curb's rules were enforced over the last 12 months.

"Patrol" = an officer wrote a ticket of the matching kind on this curb or within one block
(R metres, measured between block midpoints) during the period the rule was in force:
  street cleaning -> each sweep (start to end, with a little slack)
  meters          -> each metered clock hour
  time limits     -> each day the limit applied
The curb's own tickets are counted too. A curb where everyone obeys the rule never gets a ticket
even when officers come by every day, which is why patrol near the curb, not the curb's own
count, sets the color. Holidays are left out the way SFMTA enforces them, and so are days missing
from the city's citation feed. Writes data/danger.json.
"""
import bisect, collections, csv, datetime, gzip, json, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo
from sweepcheck import windows, FRM, TO, day_minute, SLACK_BEFORE, SLACK_AFTER
from tickets import holiday_map

R = 120.0                                            # metres: about one short block
MIN_PERIODS = {'sweep': 8, 'meter': 200, 'limit': 40}
# patrol share at which a rule turns orange / red (chosen from the city-wide spread: see summary printout)
CUTS = {'sweep': (0.40, 0.75), 'meter': None, 'limit': None}


def midpoints(b):
    D = b.D
    out = []
    for ln in D['sl']:
        c = b.lines[ln]
        out.append(c[len(c) // 2] if len(c) > 2 else ((c[0][0] + c[-1][0]) / 2, (c[0][1] + c[-1][1]) / 2))
    return out


def neighbours(mids, r):
    grid = collections.defaultdict(list)
    for i, m in enumerate(mids):
        grid[(int(m[0] * 500), int(m[1] * 500))].append(i)
    out = []
    for i, m in enumerate(mids):
        kx, ky = int(m[0] * 500), int(m[1] * 500)
        nb = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in grid.get((kx + dx, ky + dy), ()):
                    if math.hypot((mids[j][0] - m[0]) * geo.MX, (mids[j][1] - m[1]) * geo.MY) <= r:
                        nb.append(j)
        out.append(nb)
    return out


def quantiles(v):
    v = sorted(v)
    return [round(v[int(p * (len(v) - 1))], 3) for p in (.1, .25, .5, .75, .9)] if v else []


def main():
    b = geo.Bundle()
    D = b.D
    n = b.nsides
    curbs = {int(k): v for k, v in json.load(open(os.path.join(geo.ROOT, 'data', 'curbs.json'))).items()}
    gaps = set(json.load(open(os.path.join(geo.ROOT, 'data', 'feed_days.json')))['gaps'])
    hol = holiday_map([2025, 2026, 2027])
    days = [FRM + datetime.timedelta(i) for i in range((TO - FRM).days + 1)]
    days = [d for d in days if d.isoformat() not in gaps]
    side_index = {(ln, sg): i for i, (ln, sg) in enumerate(zip(D['sl'], D['sg']))}
    by_line = collections.defaultdict(list)
    for i, ln in enumerate(D['sl']):
        by_line[ln].append(i)

    # tickets per side and kind; centre-line tickets (side unknown) count toward both sides' patrol, not their own counts
    own = collections.defaultdict(list)
    patrol = collections.defaultdict(list)
    with gzip.open(os.path.join(geo.ROOT, 'data', 'tickets_sided.csv.gz'), 'rt', encoding='utf-8', newline='') as f:
        for r in csv.DictReader(f):
            ln, sg, k, t = int(r['line']), int(r['sign']), r['kind'], int(r['minute'])
            if sg:
                i = side_index.get((ln, sg))
                if i is None:
                    i = (by_line.get(ln) or [None])[0]
                if i is None:
                    continue
                own[(k, i)].append(t)
                patrol[(k, i)].append(t)
            else:
                for i in by_line.get(ln, ()):
                    patrol[(k, i)].append(t)
    for v in list(own.values()) + list(patrol.values()):
        v.sort()

    nb = neighbours(midpoints(b), R)
    out = {k: [None] * n for k in ('sw_p', 'sw_o', 'sw_n', 'sw_c', 'mt_p', 'mt_n', 'mt_c', 'lm_p', 'lm_n', 'lm_c', 'peak_m', 'peak_l', 'peak_s', 'wh_c')}
    for i in range(n):
        if own.get(('white', i)):
            out['wh_c'][i] = len(own[('white', i)])

    def peak(minutes_lists):
        h = [0] * 24
        for L in minutes_lists:
            for t in L:
                h[(t // 60) % 24] += 1
        if sum(h) < 25:
            return None
        return max(range(24), key=lambda s: h[s] + h[(s + 1) % 24])     # start of the busiest 2-hour stretch

    for i in range(n):
        lists = [patrol[('sweep', j)] for j in nb[i] if patrol.get(('sweep', j))]
        win = windows([D['rules'][k] for k in D['sets'][D['ss'][i]]], days, hol)
        if len(win) >= MIN_PERIODS['sweep']:
            mine = own.get(('sweep', i), [])
            hit = hit_own = 0
            for a, z in win:
                lo, hi = a - SLACK_BEFORE, z + SLACK_AFTER
                k = bisect.bisect_left(mine, lo)
                o = k < len(mine) and mine[k] <= hi
                hit_own += o
                if o or any((lambda L, k2: k2 < len(L) and L[k2] <= hi)(L, bisect.bisect_left(L, lo)) for L in lists):
                    hit += 1
            out['sw_p'][i], out['sw_o'][i], out['sw_n'][i], out['sw_c'][i] = hit / len(win), hit_own / len(win), len(win), len(mine)
            out['peak_s'][i] = peak(lists)

        cb = curbs.get(i)
        if not cb:
            continue
        tl = cb['tl']
        # metered clock hours: an hour counts when the meter runs for both of its half hours
        mhours = [h for h in range(24)]
        mday = [[h for h in range(24) if tl[d][2 * h] == 2 and tl[d][2 * h + 1] == 2] for d in range(7)]
        lday = [any(s == 1 for s in tl[d]) for d in range(7)]
        if any(mday):
            hrs = set()
            for j in nb[i]:
                for t in patrol.get(('meter', j), ()):
                    hrs.add(t // 60)
            per = hit = 0
            for d in days:
                h = hol.get(d)
                if h:                                    # meters stop only on the three major holidays
                    continue
                base = day_minute(d) // 60
                for hh in mday[d.weekday()]:
                    per += 1
                    hit += (base + hh) in hrs
            if per >= MIN_PERIODS['meter']:
                out['mt_p'][i], out['mt_n'][i], out['mt_c'][i] = hit / per, per, len(own.get(('meter', i), []))
                out['peak_m'][i] = peak([patrol[('meter', j)] for j in nb[i] if patrol.get(('meter', j))])
        if any(lday):
            dset = set()
            for j in nb[i]:
                for t in patrol.get(('limit', j), ()):
                    dset.add(t // 1440)
            per = hit = 0
            for d in days:
                if d in hol or not lday[d.weekday()]:    # time limits are off on every listed holiday
                    continue
                per += 1
                hit += (day_minute(d) // 1440) in dset
            if per >= MIN_PERIODS['limit']:
                out['lm_p'][i], out['lm_n'][i], out['lm_c'][i] = hit / per, per, len(own.get(('limit', i), []))
                out['peak_l'][i] = peak([patrol[('limit', j)] for j in nb[i] if patrol.get(('limit', j))])

    json.dump(out, open(os.path.join(geo.ROOT, 'data', 'danger.json'), 'w'))
    for k in ('sw_p', 'sw_o', 'mt_p', 'lm_p'):
        v = [x for x in out[k] if x is not None]
        print(k, 'sides', len(v), 'quantiles p10..p90', quantiles(v))
    for k in ('mt_c', 'lm_c', 'sw_c'):
        v = [x for x in out[k] if x is not None]
        print(k, 'own tickets/yr quantiles', quantiles(v), 'total', sum(v))


if __name__ == '__main__':
    main()
