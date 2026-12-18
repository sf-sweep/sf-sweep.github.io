"""White (passenger loading) zones, with a weekly timeline of what each zone allows.

From SFMTA's Digital Curb: every zone that carries a passenger loading rule, plus every other rule
on that same stretch of curb, so the page can say when the zone is loading-only and when anyone
may park there. States per half hour (Mon..Sun x 48):
  0 open parking (no limit)   1 time-limited parking   2 metered parking   3 no parking
  4 other loading (commercial, bus, taxi)   5 passenger loading (white)   6 accessible passenger loading
Each zone also carries its loading time limit in minutes ('stay': 5 on almost every zone, up to 30 on a few).
Street cleaning is not folded in here: the page overlays the Public Works sweep schedule of the zone's curb,
which is more complete than the sweep rules the Digital Curb carries on white zones.
Writes data/whites.json.
"""
import collections, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo
from curbs import DAYS, SLOTS, slot, minutes, NOPARK, LOADING


def main():
    b = geo.Bundle()
    rows = geo.raw('white_zones.json.gz')
    zones = collections.defaultdict(list)
    for r in rows:
        zones[r['CURB_ZONE_ID']].append(r)
    out = []
    for zid, rs in zones.items():
        g = next((r['_g'] for r in rs if r.get('_g')), None)
        if not g:
            continue
        path = max(g, key=len)
        grid = [[(99, 0)] * SLOTS for _ in range(7)]       # (priority, state): lower priority number wins
        lim = rate = 0
        stays = collections.Counter()
        for r in sorted(rs, key=lambda r: r.get('CURB_POLICY_PRIORITY') or 99):
            cat = r['POLICY_CATEGORY']
            if cat in ('Passenger Loading', 'Accessible Passenger Loading'):
                st = 5 if cat == 'Passenger Loading' else 6
                stays[minutes(r['MAX_STAY'], r['MAX_STAY_UNIT']) or 5] += 1
            elif cat == 'General Parking':
                m = minutes(r['MAX_STAY'], r['MAX_STAY_UNIT'])
                st = 2 if r['PAID_PARKING_FLAG'] == 'Y' else (1 if m and m < 1440 else 0)
                if st == 1:
                    lim = m
                if st == 2 and r.get('RATE'):
                    rate = max(rate, float(r['RATE']))
            elif cat in NOPARK:
                st = 3
            elif cat in LOADING:
                st = 4
            elif cat == 'Residential Permit Parking':
                continue
            else:
                st = 4
            pr = r.get('CURB_POLICY_PRIORITY') or 99
            a, z = slot(r['TIME_START_NUM']), slot(r['TIME_END_NUM'])
            for dname in (r['DAYS_OF_WEEK'] or '').split(','):
                if dname not in DAYS:
                    continue
                d = DAYS.index(dname)
                for t in range(a, z):
                    if pr < grid[d][t][0]:
                        grid[d][t] = (pr, st)
        tl = [[c[1] if c[0] < 99 else 0 for c in day] for day in grid]
        if not any(v in (5, 6) for day in tl for v in day):
            continue
        mid = path[len(path) // 2]
        n = b.nearest(mid[0], mid[1], 30)
        side = b.side_of.get((n[0], n[2])) if n and n[1] > 1.5 else None
        r0 = rs[0]
        out.append({'id': zid, 'path': [[round(p[0], 6), round(p[1], 6)] for p in path], 'tl': tl, 'side': side,
                    'street': r0.get('STREET_NAME'), 'from': r0.get('CROSS_STREET_START_NAME'), 'to': r0.get('CROSS_STREET_END_NAME'),
                    'ft': round(float(r0.get('LENGTH_FT') or 0)), 'spaces': int(r0.get('NUM_SPACES') or 0), 'lim': lim or 0, 'rate': rate,
                    'stay': stays.most_common(1)[0][0] if stays else 5})
    json.dump(out, open(os.path.join(geo.ROOT, 'data', 'whites.json'), 'w'))
    st = collections.Counter()
    for z in out:
        st['on a map curb' if z['side'] is not None else 'no curb'] += 1
        st['open to park some hours'] += any(v in (0, 1, 2) for day in z['tl'] for v in day)
        st['white at Fri 9 PM'] += z['tl'][4][42] in (5, 6)
        st['white at Tue noon'] += z['tl'][1][24] in (5, 6)
    print('white zones', len(out), dict(st))


if __name__ == '__main__':
    main()
