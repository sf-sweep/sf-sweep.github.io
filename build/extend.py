"""Add streets the sweeping schedule leaves out but that have curb rules or tickets on them.

The base bundle (from the original page, archive/index-v1-use-my-location.html) only holds street
segments with a sweeping schedule. Parking rules and tickets also live on streets the schedule
skips (much of Russian Hill, Nob Hill, North Beach, the Tenderloin). Those segments are appended
with two curb sides each and an empty sweep schedule. Writes data/bundle.json, which every later
step (and the page) uses.
"""
import collections, json, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo

BASE = os.path.join(geo.ROOT, 'archive', 'index-v1-use-my-location.html')
OUT = os.path.join(geo.ROOT, 'data', 'bundle.json')
SMALL = {'and', 'of', 'the', 'de', 'la', 'del'}


def title(s):
    out = []
    for w in (s or '').lower().split():
        if w in SMALL and out:
            out.append(w)
        elif w.startswith("o'") and len(w) > 2:
            out.append("O'" + w[2:].capitalize())
        elif w.startswith('mc') and len(w) > 3:
            out.append('Mc' + w[2:].capitalize())
        else:
            out.append(w[:1].upper() + w[1:])
    return ' '.join(out)


def encode(coords, o):
    out, px, py = [], 0, 0
    for lon, lat in coords:
        x, y = round((lon - o[0]) * 1e6), round((lat - o[1]) * 1e6)
        out += [x - px, y - py]
        px, py = x, y
    return out


def compass_of(angle):
    """Angle of the outward normal (radians, east = 0, counter-clockwise) -> index in D['compass']."""
    deg = (90 - math.degrees(angle)) % 360          # bearing: north = 0, clockwise
    return int(((deg + 22.5) % 360) // 45)


def main():
    b = geo.Bundle(BASE)
    D = b.D
    streets = geo.raw('streets.json.gz')
    have = set(D['cnn'])
    cands = {}
    for s in streets:
        try:
            cnn = int(float(s['cnn']))
        except (TypeError, ValueError):
            continue
        g = (s.get('line') or {}).get('coordinates') or []
        if cnn in have or len(g) < 2 or s.get('classcode') in ('1', '6'):
            continue
        cands[cnn] = s
    # evidence: a Digital Curb blockface, or tickets addressed to the segment
    curb = collections.Counter()
    for r in geo.raw('curb_sides.json.gz'):
        try:
            curb[int(r['STREET_CNN'])] += 1
        except (TypeError, ValueError):
            pass
    A = collections.defaultdict(list)
    for cnn, s in cands.items():
        A[geo.norm_street(s['streetname'])].append((cnn, s))
    tickets = collections.Counter()
    for r in geo.raw('citations.csv.gz'):
        p = geo.parse_location(r['citation_location'])
        if not p:
            continue
        for cnn, s in A.get(geo.norm_street(p[1]), ()):
            try:
                lo = min(int(float(s[k])) for k in ('lf_fadd', 'rt_fadd') if s.get(k) not in (None, '0', '0.0'))
                hi = max(int(float(s[k])) for k in ('lf_toadd', 'rt_toadd') if s.get(k) not in (None, '0', '0.0'))
            except ValueError:
                continue
            if lo <= p[0] <= hi:
                tickets[cnn] += 1
                break
    add = [c for c in cands if curb[c] or tickets[c] >= 10]
    names = {n.upper(): i for i, n in enumerate(D['names'])}
    strs = {n.upper(): i for i, n in enumerate(D['strs'])}

    def idx(table, lookup, raw):
        key = title(raw).upper()
        if key not in lookup:
            lookup[key] = len(table)
            table.append(title(raw))
        return lookup[key]

    empty = len(D['sets'])
    D['sets'].append([])
    first = len(D['cnn'])
    for cnn in sorted(add):
        s = cands[cnn]
        g = [tuple(p) for p in s['line']['coordinates']]
        ln = len(D['cnn'])
        D['cnn'].append(cnn)
        D['L'].append(encode(g, D['o']))
        D['bn'].append(idx(D['names'], names, s['streetname']))
        f, t = (s.get('f_st') or '').strip(), (s.get('t_st') or '').strip()
        D['bf'].append(idx(D['strs'], strs, f) if f and f.upper() not in ('END', 'MID BLOCK') else -1)
        D['bt'].append(idx(D['strs'], strs, t) if t and t.upper() not in ('END', 'MID BLOCK') else -1)
        heading = math.atan2((g[-1][1] - g[0][1]) * geo.MY, (g[-1][0] - g[0][0]) * geo.MX)
        for sign in (1, -1):                         # +1 = right of the stored direction
            D['sl'].append(ln)
            D['sg'].append(sign)
            D['sc'].append(compass_of(heading - sign * math.pi / 2))
            D['ss'].append(empty)
    # segments in the bundle with only one curb side: add the other side when SFMTA has a curb record for it
    from curbs import blockface_sides
    have_side = set(zip(D['sl'], D['sg']))
    filled = 0
    for ln, sg in sorted(set(blockface_sides(b).values())):
        if (ln, sg) in have_side or ln >= len(b.lines):
            continue
        c = b.lines[ln]
        heading = math.atan2((c[-1][1] - c[0][1]) * geo.MY, (c[-1][0] - c[0][0]) * geo.MX)
        D['sl'].append(ln); D['sg'].append(sg); D['sc'].append(compass_of(heading - sg * math.pi / 2)); D['ss'].append(empty)
        have_side.add((ln, sg))
        filled += 1
    print('other sides added on scheduled segments:', filled)
    # dashed "rules but no schedule" strokes now drawn as real curbs: drop the ones that sit on an added segment
    nb = geo.Bundle.__new__(geo.Bundle)
    added = [[tuple(p) for p in cands[c]['line']['coordinates']] for c in sorted(add)]
    grid = collections.defaultdict(list)
    for k, c in enumerate(added):
        for p in c:
            grid[(int(p[0] * 1000), int(p[1] * 1000))].append(k)
    keep = []
    for a in D['other']:
        c = geo.decode(a, D['o'])
        m = c[len(c) // 2]
        near = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for k in grid.get((int(m[0] * 1000) + dx, int(m[1] * 1000) + dy), ()):
                    q = added[k]
                    for j in range(len(q) - 1):
                        ax, ay = (q[j][0] - m[0]) * geo.MX, (q[j][1] - m[1]) * geo.MY
                        bx, by = (q[j + 1][0] - m[0]) * geo.MX, (q[j + 1][1] - m[1]) * geo.MY
                        dxx, dyy = bx - ax, by - ay
                        l2 = dxx * dxx + dyy * dyy or 1
                        t = max(0, min(1, (-ax * dxx - ay * dyy) / l2))
                        if math.hypot(ax + t * dxx, ay + t * dyy) < 20:
                            near = True
        if not near:
            keep.append(a)
    dropped = len(D['other']) - len(keep)
    D['other'] = keep
    D['meta']['extra'] = {'segments': len(add), 'first_line': first, 'empty_set': empty}
    json.dump(D, open(OUT, 'w'), separators=(',', ':'))
    print('added segments', len(add), 'sides', 2 * len(add), '(curb data', sum(1 for c in add if curb[c]), ', tickets only', sum(1 for c in add if not curb[c]), ')',
          'dashed strokes dropped', dropped, 'kept', len(keep))


if __name__ == '__main__':
    main()
