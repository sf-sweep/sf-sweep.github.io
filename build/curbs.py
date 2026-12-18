"""What the curb lets the public do, hour by hour, for every map curb side.

Main source: SFMTA's Digital Curb (every curb zone and every rule on it). Where a side has no
Digital Curb record, fall back to DataSF meters + meter schedules, then to DataSF's parking
regulations (time limits and permit areas).

Each side gets a weekly timeline in half-hour slots (Mon..Sun x 48). States:
  0 = free (no posted limit; the city-wide 72-hour rule still applies)
  1 = time limit (minutes in `lim`; permit holders of the listed area are exempt)
  2 = meter (pay; `lim` is the meter's maximum stay, 0 = none)
  3 = no parking (tow-away lanes, peak-hour restrictions; street cleaning is left out, the map has it already)
  4 = loading only (commercial or passenger loading covers most of the curb)
Writes data/curbs.json.
"""
import collections, json, math, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo

DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
JS_DOW = [1, 2, 3, 4, 5, 6, 0]                     # Mon..Sun -> JS getUTCDay()
SLOTS = 48
NOPARK = {'No Parking', 'No Parking Some Time', 'No Parking Anytime', 'No Stopping'}
LOADING = {'Commercial Loading', 'Passenger Loading', 'Accessible Passenger Loading', 'General Loading',
           'Six Wheeled Truck Loading', 'Transit Vehicle Loading', 'Commuter Shuttle Loading', 'Tour Bus Loading', 'Taxi Stand'}


def slot(t):
    """1830.0 -> 37 (the half hour that starts at 18:30); 2359 counts as the end of the day."""
    t = int(round(t or 0))
    if t >= 2359:
        return SLOTS
    return min(SLOTS, (t // 100) * 2 + (1 if t % 100 >= 30 else 0))


def minutes(stay, unit):
    if stay is None:
        return None
    u = (unit or '').lower()
    return int(stay) * (60 if u.startswith('hour') else 1 if u.startswith('min') else 1440 if u.startswith('day') else 60)


def sweep_slots(rules):
    """Half-hour slots (day index Mon=0, slot) that street cleaning covers on any week of the month."""
    out = set()
    for dow, fr, to, mask, hol in rules:
        d = JS_DOW.index(dow)
        for s in range(fr * 2, to * 2):
            out.add((d, s))
    return out


def blockface_sides(b):
    """BLOCKFACE_ID -> (line, sign): every vertex of the blockface's zones votes for a side of its street segment."""
    votes, near = collections.defaultdict(collections.Counter), collections.defaultdict(lambda: 1e9)
    lines = {}
    for name in ('curb_sides.json.gz', 'curb_sides2.json.gz'):
        if not os.path.exists(os.path.join(geo.RAW, name)):
            continue
        for r in geo.raw(name):
            k = r['BLOCKFACE_ID']
            try:
                ln = b.line_of_cnn[int(r['STREET_CNN'])]
            except (KeyError, TypeError, ValueError):
                continue
            lines[k] = ln
            for path in (r.get('_g') or []):
                for p in path:
                    d, sg, f = b.where(ln, p[0], p[1])
                    if d > 1.5:                        # a vertex on the centre line says nothing about the side
                        votes[k][sg] += 1
                    near[k] = min(near[k], d)
    return {k: (lines[k], v.most_common(1)[0][0]) for k, v in votes.items() if near[k] <= 40}


def from_digital_curb(b, sweep_of_side, meter_info=None):
    bf_side = blockface_sides(b)
    by_side = collections.defaultdict(list)
    for r in geo.raw('curb_policies.json.gz'):
        s = bf_side.get(r['BLOCKFACE_ID'])
        if s is not None:
            by_side[s].append(r)
    # blockface-length default zones (often duplicated): keep one per blockface; they fill only uncovered curb
    full = collections.defaultdict(dict)
    if os.path.exists(os.path.join(geo.RAW, 'curb_full.json.gz')):
        for r in geo.raw('curb_full.json.gz'):
            z = full[r['BLOCKFACE_ID']]
            z.setdefault(r['CURB_ZONE_ID'], []).append(r)
    out = {}
    for s, rows in by_side.items():
        side = b.side_of.get(s)
        sweep = sweep_of_side.get(side, set())
        acc = [[collections.Counter() for _ in range(SLOTS)] for _ in DAYS]
        lims, rates, rpp, spaces = collections.Counter(), [], collections.Counter(), 0.0
        per_bf = collections.defaultdict(list)
        for r in rows:
            per_bf[r['BLOCKFACE_ID']].append({k.lower() if k.isupper() and len(k) <= 3 else k: v for k, v in r.items()})   # statistic names come back upper-cased
        for bf in set(per_bf) | {k for k in full if bf_side.get(k) == s}:
            bacc = [[collections.Counter() for _ in range(SLOTS)] for _ in DAYS]

            def add(r, ft, into):
                nonlocal spaces, rates
                cat = r['POLICY_CATEGORY']
                days = [DAYS.index(x) for x in (r['DAYS_OF_WEEK'] or '').split(',') if x in DAYS]
                a, z = slot(r['TIME_START_NUM']), slot(r['TIME_END_NUM'])
                if r.get('POLICY_SUPER_CATEGORY') == 'Driveways & Curb Ramps':
                    kind = 9                                   # counts toward coverage, never a state
                elif cat == 'Residential Permit Parking':
                    m = re.search(r'Residential Permit (\w+)', r.get('POLICY_SUB_CATEGORY') or '')
                    if m and m.group(1) != 'Presidio':
                        rpp[m.group(1)] += ft
                    return
                elif cat == 'General Parking':
                    mins = minutes(r['MAX_STAY'], r['MAX_STAY_UNIT'])
                    paid = r['PAID_PARKING_FLAG'] == 'Y'
                    kind = 2 if paid else (1 if mins and mins < 24 * 60 else 0)
                    if kind:
                        lims[(kind, mins or 0)] += (ft(0, 0) if callable(ft) else ft) * max(1, z - a) * len(days)
                    if paid:
                        rates += [float(x) for x in (r.get('rlo'), r.get('rhi'), r.get('RATE')) if x and float(x) > 0]
                    spaces = max(spaces, float(r.get('sp') or 0))
                elif cat in NOPARK:
                    kind = 3
                elif cat in LOADING:
                    kind = 4
                else:
                    return
                for d in days:
                    for t in range(a, z):
                        if kind == 3 and (d, t) in sweep:
                            continue                       # street cleaning: already on the map
                        into[d][t][kind] += ft if not callable(ft) else ft(d, t)
            for r in per_bf.get(bf, ()):
                ft = float(r.get('ft') or 0)
                if ft:
                    add(r, ft, bacc)
            zones = full.get(bf)
            if zones:
                zid = sorted(zones)[0]
                bflen = float(zones[zid][0].get('BLOCKFACE_LENGTH_FT') or 0)
                covered = max((sum(c.values()) for day in bacc for c in day), default=0)
                gap = max(0.0, bflen - covered)
                if gap > 1:
                    mi = (meter_info or {}).get(s)
                    metered = min(gap, 20.0 * mi['nM']) if mi and mi['nM'] >= 3 else 0.0
                    for r in zones[zid]:
                        if metered and r['POLICY_CATEGORY'] == 'General Parking':
                            # DataSF lists working meters here that the curb record leaves out: that much of the gap is metered while they run
                            add(r, lambda d, t: gap - metered if mi['tl'][d][t] == 2 else gap, bacc)
                            for d in range(7):
                                for t in range(SLOTS):
                                    if mi['tl'][d][t] == 2:
                                        bacc[d][t][2] += metered
                        else:
                            add(r, gap, bacc)
            for d in range(7):
                for t in range(SLOTS):
                    acc[d][t].update(bacc[d][t])
        total = max((sum(c.values()) for day in acc for c in day), default=0)
        used = max((sum(v for k, v in c.items() if k != 9) for day in acc for c in day), default=0)
        if not used:
            continue
        tl = []
        for d in range(7):
            row = []
            for t in range(SLOTS):
                c = acc[d][t]
                park = {k: c[k] for k in (0, 1, 2) if c[k]}
                P = sum(park.values())
                if P >= max(18.0, 0.2 * used):         # at least a car length of the curb is open to the public
                    st = max(park, key=park.get)
                elif c[3] or c[4]:
                    st = 4 if c[4] > c[3] else 3
                elif (d, t) in sweep:
                    st = None                          # only the sweep applies now: show what the curb is otherwise
                else:
                    st = 0
                row.append(st)
            tl.append(row)
        # half hours where only the sweep applied: take what the curb is at that time on the other days
        for d in range(7):
            for t in range(SLOTS):
                if tl[d][t] is None:
                    other = collections.Counter(tl[e][t] for e in range(7) if tl[e][t] is not None)
                    row = tl[d]
                    tl[d][t] = other.most_common(1)[0][0] if other else next((row[u] for u in list(range(t - 1, -1, -1)) + list(range(t + 1, SLOTS)) if row[u] is not None), 0)
        c0 = b.lines[s[0]]
        length_ft = 3.281 * sum(math.hypot((c0[k + 1][0] - c0[k][0]) * geo.MX, (c0[k + 1][1] - c0[k][1]) * geo.MY) for k in range(len(c0) - 1))
        lim1 = max((k for k in lims if k[0] == 1), key=lims.get, default=None)
        lim2 = max((k for k in lims if k[0] == 2), key=lims.get, default=None)
        out[side] = {'tl': tl, 'lim': (lim1[1] if lim1 else 0), 'mlim': (lim2[1] if lim2 else 0),
                     'rpp': sorted(rpp, key=lambda k: -rpp[k])[:2], 'rate': [min(rates), max(rates)] if rates else None,
                     'src': 'curb', 'cov': round(total / max(1.0, length_ft), 2)}
    return out


def from_meters(b):
    """Sides with active on-street meters, with schedules from DataSF (for sides the Digital Curb lacks)."""
    post_side = {}
    for m in geo.raw('meters.csv.gz'):
        if m['active_meter_flag'] not in ('M', 'T') or m['on_offstreet_type'] != 'ON':
            continue
        try:
            ln = b.line_of_cnn[int(float(m['street_seg_ctrln_id']))]
            lon, lat = float(m['longitude']), float(m['latitude'])
        except (KeyError, TypeError, ValueError):
            continue
        d, sg, f = b.where(ln, lon, lat)
        if d <= 30 and m['cap_color'] in ('Grey', 'Green'):
            post_side[m['post_id']] = (ln, sg)
    per = collections.defaultdict(lambda: {'n': set(), 'm': set(), 'op': collections.defaultdict(collections.Counter), 'lim': collections.Counter(), 'rate': []})
    working = {m['post_id'] for m in geo.raw('meters.csv.gz') if m['active_meter_flag'] == 'M'}
    codes = {'Mo': 0, 'Tu': 1, 'We': 2, 'Th': 3, 'Fr': 4, 'Sa': 5, 'Su': 6}
    for p in geo.raw('policies.csv.gz'):
        s = post_side.get(p['postid'])
        if s is None or p['scheduletype'] not in ('OP', 'TOW') or p['dayofweek'] not in codes:
            continue
        x = per[s]
        x['n'].add(p['postid'])
        if p['postid'] in working:
            x['m'].add(p['postid'])
        h1, m1 = map(int, p['starttime'].split(':'))
        h2, m2 = map(int, p['endtime'].split(':'))
        a, z = slot(h1 * 100 + m1), slot(h2 * 100 + m2 if (h2, m2) != (24, 0) else 2359)
        st = 2 if p['scheduletype'] == 'OP' else 3
        for t in range(a, z):
            x['op'][(codes[p['dayofweek']], t)][st] += 1
        if st == 2:
            try:
                lm = int(float(p['timelimitminutes'] or 0))
                x['lim'][lm if lm < 1440 else 0] += 1
                x['rate'].append(float(p['hourlyrate'] or 0) * 100)
            except ValueError:
                pass
    out, info = {}, {}
    for s, x in per.items():
        side = b.side_of.get(s)
        if side is None:
            continue
        n = len(x['n'])
        tl0 = [[0] * SLOTS for _ in range(7)]
        for (d, t), c in x['op'].items():
            if c[2] >= 0.5 * n:
                tl0[d][t] = 2
        info[s] = {'nM': len(x['m']), 'tl': tl0}
        c0 = b.lines[s[0]]
        length_ft = 3.281 * sum(math.hypot((c0[k + 1][0] - c0[k][0]) * geo.MX, (c0[k + 1][1] - c0[k][1]) * geo.MY) for k in range(len(c0) - 1))
        if n < 3 or n * 20 < 0.3 * length_ft:          # a few meters round the corner do not make a metered block
            continue
        tl = [[0] * SLOTS for _ in range(7)]
        for (d, t), c in x['op'].items():
            st, k = c.most_common(1)[0]
            if k >= 0.5 * n:
                tl[d][t] = st
        out[side] = {'tl': tl, 'lim': 0, 'mlim': x['lim'].most_common(1)[0][0] if x['lim'] else 0, 'rpp': [],
                     'rate': [min(x['rate']), max(x['rate'])] if x['rate'] else None, 'src': 'meters', 'meters': n}
    return out, post_side, info


DAYSPEC = {'M-F': [0, 1, 2, 3, 4], 'M-SA': [0, 1, 2, 3, 4, 5], 'M-S': [0, 1, 2, 3, 4, 5], 'M-SU': list(range(7)),
           'M,TH': [0, 3]}


def from_regs(b):
    """DataSF time limits and permit areas, placed on sides by geometry."""
    out = {}
    for r in geo.raw('regs.json.gz'):
        reg = (r.get('regulation') or '').strip().lower()
        if reg != 'time limited':
            continue
        try:
            lim = int(round(float(r.get('hrlimit') or 0) * 60))
            a, z = slot(float(r['hrs_begin'])), slot(float(r['hrs_end']))
        except (TypeError, ValueError, KeyError):
            continue
        days = DAYSPEC.get((r.get('days') or '').upper().replace(' ', ''))
        if not lim or lim >= 1440 or not days or z <= a:
            continue
        votes = collections.Counter()
        for path in (r.get('shape') or {}).get('coordinates', []):
            for k in range(len(path)):
                p = path[k]
                n = b.nearest(p[0], p[1], 25)
                if n and n[1] > 2:
                    votes[(n[0], n[2])] += 1
                if k + 1 < len(path):                      # also the midpoints: long straight blocks have only two vertices
                    q = path[k + 1]
                    n = b.nearest((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, 25)
                    if n and n[1] > 2:
                        votes[(n[0], n[2])] += 2
        if not votes:
            continue
        best, v = votes.most_common(1)[0]
        side = b.side_of.get(best)
        if side is None:
            continue
        tl = [[0] * SLOTS for _ in range(7)]
        for d in days:
            for t in range(a, z):
                tl[d][t] = 1
        rpp = [x for x in (r.get('rpparea1'), r.get('rpparea2')) if x and x not in ('0', 'None')]
        out[side] = {'tl': tl, 'lim': lim, 'mlim': 0, 'rpp': rpp, 'rate': None, 'src': 'regs'}
    return out


def main():
    b = geo.Bundle()
    D = b.D
    sweep_of_side = {i: sweep_slots([D['rules'][k] for k in D['sets'][st]]) for i, st in enumerate(D['ss'])}
    me, post_side, minfo = from_meters(b)
    dc = from_digital_curb(b, sweep_of_side, minfo)
    rg = from_regs(b)
    final, src = {}, collections.Counter()
    for side in range(b.nsides):
        x = dc.get(side)
        if x is not None and x['cov'] < 0.45 and (side in me or side in rg or all(v == 3 for day in x['tl'] for v in day)):
            x = None                                    # the curb record covers too little of this side: use the other files
        x = x or me.get(side) or rg.get(side)
        if x is None:
            continue
        if x['src'] == 'curb' and side in rg and not x['rpp'] and rg[side]['rpp']:
            x['rpp'] = rg[side]['rpp']              # permit area letter from the regulations file when the curb record has none
        final[side] = x
        src[x['src']] += 1
    json.dump({str(k): v for k, v in final.items()}, open(os.path.join(geo.ROOT, 'data', 'curbs.json'), 'w'))
    # what the map would show at Tuesday noon
    noon = collections.Counter(x['tl'][1][24] for x in final.values())
    print('sides with curb rules:', len(final), 'of', b.nsides, dict(src))
    print('Tuesday noon:', {['free', 'time limit', 'meter', 'no parking', 'loading'][k]: v for k, v in sorted(noon.items())})
    lims = collections.Counter(x['lim'] for x in final.values() if x['tl'][1][24] == 1)
    print('time limits at Tue noon (minutes):', lims.most_common(8))
    print('digital curb sides', len(dc), 'meter sides', len(me), 'regs sides', len(rg))


if __name__ == '__main__':
    main()
