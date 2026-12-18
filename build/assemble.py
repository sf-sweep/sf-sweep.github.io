"""Pack everything into the page: rewrites the data block inside site/index.html.

Adds to the original bundle:
  pd  day patterns (half-hour slots, run-length: [slot, state, slot, state, ...])
  pw  week patterns (7 indexes into pd, Monday first)
  pr  curb regimes [week, time limit min, meter limit min, permit areas, rate low cents, rate high cents]
  pk  regime per curb side (-1: no rules on file)
  dz  per side: main rule ('m' meter, 'l' time limit, 's' street cleaning, 'n' no parking most of the week, '-' none) + level ('1' loose .. '3' strict, '0' unknown)
  dq  per side metric strings (one char = share 0..63/63, '.' = none): sweep patrol, sweep own, meter patrol, limit patrol, peak hour
  dn  per side counts (two chars base 64): sweeps in the year, own sweep / meter / limit / white-zone tickets
  wz  white zones [line, side, week, spaces, street index, time limit, meter rate, loading minutes]
  ad  house numbers per centreline line, for address search (see addresses())
Run after extend.py, tickets.py, curbs.py, danger.py, whites.py.
"""
import collections, datetime, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo, window
from extend import encode, title

B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
# patrol shares where a rule turns orange, then red; meters are judged on a 2-hour unpaid stay.
# One scale for every rule (Nov 17, 2026): green (Loose) under 5%, red (Strict) from 20%. The share is
# an estimate with error both ways, so green only goes where tickets almost never turned up, and a
# 1-in-5 chance is red whatever the rule. The split of each rule is printed below.
CUT = {'s': (0.05, 0.20), 'm': (0.05, 0.20), 'l': (0.05, 0.20)}


def c1(x):
    return '.' if x is None else B64[max(0, min(63, round(x * 63)))]


def c2(n):
    if n is None:
        return '..'
    n = max(0, min(4095, int(n)))
    return B64[n // 64] + B64[n % 64]


def rle(day):
    out = [0, day[0]]
    for t in range(1, len(day)):
        if day[t] != day[t - 1]:
            out += [t, day[t]]
    return out


def addresses(D):
    """House-number ranges per curb side, from the city's street file, so the page can find '545 Folsom St'.
    Ten chars per centreline line (base 64): the right side (sign +1), then the left (sign -1), each as
    low number (3 chars) and (high - low) * 2 + 1-if-numbers-rise-along-the-stored-line (2 chars). 'AAAAA': none."""
    import math
    lines = [geo.decode(a, D['o']) for a in D['L']]
    of = {c: i for i, c in enumerate(D['cnn'])}
    out = [['AAAAA', 'AAAAA'] for _ in lines]
    n = 0
    for s in geo.raw('streets.json.gz'):
        try:
            ln = of.get(int(float(s['cnn'])))
        except (TypeError, ValueError):
            continue
        g = (s.get('line') or {}).get('coordinates') or []
        if ln is None or len(g) < 2:
            continue
        c = lines[ln]
        same = math.hypot(c[0][0] - g[0][0], c[0][1] - g[0][1]) <= math.hypot(c[0][0] - g[-1][0], c[0][1] - g[-1][1])
        for side, sign in (('rt', 1 if same else -1), ('lf', -1 if same else 1)):
            try:
                a, z = int(float(s[side + '_fadd'])), int(float(s[side + '_toadd']))
            except (TypeError, ValueError, KeyError):
                continue
            lo, hi = min(a, z), max(a, z)
            if lo <= 0 or hi >= 64 ** 3 or hi - lo > 2047:
                continue
            v = (hi - lo) * 2 + (1 if (z >= a) == same else 0)
            out[ln][0 if sign == 1 else 1] = B64[lo // 4096] + B64[lo // 64 % 64] + B64[lo % 64] + B64[v // 64] + B64[v % 64]
            n += 1
    print('address ranges on', n, 'curb sides')
    return ''.join(a + b for a, b in out)


def main():
    root = geo.ROOT
    D = json.load(open(os.path.join(root, 'data', 'bundle.json'), encoding='utf-8'))
    n = len(D['sl'])
    curbs = {int(k): v for k, v in json.load(open(os.path.join(root, 'data', 'curbs.json'))).items()}
    dg = json.load(open(os.path.join(root, 'data', 'danger.json')))
    whites = json.load(open(os.path.join(root, 'data', 'whites.json')))
    feed = json.load(open(os.path.join(root, 'data', 'feed_days.json')))

    pd, pd_ix, pw, pw_ix, pr, pr_ix = [], {}, [], {}, [], {}

    def week(tl):
        key = []
        for day in tl:
            r = tuple(rle(day))
            if r not in pd_ix:
                pd_ix[r] = len(pd)
                pd.append(list(r))
            key.append(pd_ix[r])
        key = tuple(key)
        if key not in pw_ix:
            pw_ix[key] = len(pw)
            pw.append(list(key))
        return pw_ix[key]

    pk = [-1] * n
    for i, x in curbs.items():
        rate = x.get('rate') or [0, 0]
        reg = (week(x['tl']), x['lim'] or 0, x['mlim'] or 0, ''.join(x['rpp'][:1]) + ('/' + x['rpp'][1] if len(x['rpp']) > 1 else ''),
               int(round(rate[0])), int(round(rate[1])))
        if reg not in pr_ix:
            pr_ix[reg] = len(pr)
            pr.append(list(reg))
        pk[i] = pr_ix[reg]

    dz, q = [], {k: [] for k in ('sw_p', 'sw_o', 'mt_p', 'lm_p', 'peak')}
    cnt = {k: [] for k in ('sw_n', 'sw_c', 'mt_c', 'lm_c', 'wh_c')}
    levels = collections.defaultdict(collections.Counter)
    for i in range(n):
        x = curbs.get(i)
        msl = lsl = 0
        if x:
            msl = sum(v == 2 for day in x['tl'] for v in day)
            lsl = sum(v == 1 for day in x['tl'] for v in day)
        main = None
        if max(msl, lsl) >= 16:
            main = 'm' if msl >= lsl else 'l'
        val = {'m': dg['mt_p'][i], 'l': dg['lm_p'][i], 's': dg['sw_p'][i]}
        if main and val[main] is None:
            main = None
        if not main and dg['sw_p'][i] is not None:
            main = 's'
        lvl = 0
        if main:
            v = val[main]
            if main == 'm':
                v = 1 - (1 - v) ** 2
            lo, hi = CUT[main]
            lvl = 1 if v < lo else 2 if v < hi else 3
            if lvl == 1 and main == 's' and x and sum(s >= 3 for day in x['tl'] for s in day) >= 0.9 * 7 * 48:
                main, lvl = 'n', 0  # no parking most of the week: few tickets because nobody parks, so not a green
            levels[main][lvl] += 1
        dz.append((main or '-') + str(lvl))
        q['sw_p'].append(c1(dg['sw_p'][i]))
        q['sw_o'].append(c1(dg['sw_o'][i]))
        q['mt_p'].append(c1(dg['mt_p'][i]))
        q['lm_p'].append(c1(dg['lm_p'][i]))
        pk_main = {'m': dg['peak_m'][i], 'l': dg['peak_l'][i], 's': dg['peak_s'][i]}.get(main)
        q['peak'].append('.' if pk_main is None else B64[pk_main])
        for k in cnt:
            cnt[k].append(c2(dg[k][i]))

    names = {nm.upper(): k for k, nm in enumerate(D['names'])}
    wz = []
    for z in whites:
        side = z['side'] if z['side'] is not None else -1
        if side >= 0:
            nm = D['bn'][D['sl'][side]]
        else:
            key = title(z['street'] or '').upper()
            if key not in names:
                names[key] = len(D['names'])
                D['names'].append(title(z['street'] or 'Unnamed'))
            nm = names[key]
        wz.append([encode([tuple(p) for p in z['path']], D['o']), side, week(z['tl']), z['spaces'], nm, z['lim'], int(round(z['rate'])), z.get('stay', 5)])

    D['pd'], D['pw'], D['pr'], D['pk'] = pd, pw, pr, pk
    D['dz'] = ''.join(dz)
    D['dq'] = {k: ''.join(v) for k, v in q.items()}
    D['dn'] = {k: ''.join(v) for k, v in cnt.items()}
    D['wz'] = wz
    D['ad'] = addresses(D)
    placed = collections.Counter()
    import csv, gzip
    with gzip.open(os.path.join(root, 'data', 'tickets_sided.csv.gz'), 'rt', encoding='utf-8', newline='') as f:
        for r in csv.DictReader(f):
            placed[r['kind']] += 1
    def pulled(what):               # date of the last pull of a source, from data/raw/PULLED.txt
        day = None
        for line in open(os.path.join(geo.RAW, 'PULLED.txt'), encoding='utf-8'):
            w = line.split()
            if len(w) > 3 and what in w[3].split(','):
                day = w[0]
        return day or datetime.date.today().isoformat()

    D['meta'].update({
        'curb': {'source': 'SFMTA Digital Curb + DataSF meters (8vzz-qzz9, qq7v-hds4) + parking regulations (hi6h-neyh)',
                 'pulled': pulled('curb'), 'sides': sum(1 for v in pk if v >= 0)},
        'tickets': {'from': window.load()[0], 'to': window.load()[1], 'gaps': feed['gaps'], 'cut': CUT,
                    'counts': {k: placed[k] for k in ('sweep', 'meter', 'limit', 'white')}},
        'white': {'zones': len(wz), 'pulled': pulled('white')},
    })
    blob = json.dumps(D, separators=(',', ':'))
    assert '</' not in blob
    html = open(geo.SITE, encoding='utf-8').read()
    html2, k = re.subn(r'(<script type="application/json" id="data">).*?(</script>)', lambda m: m.group(1) + blob + m.group(2), html, count=1, flags=re.S)
    assert k == 1
    open(geo.SITE, 'w', encoding='utf-8', newline='\n').write(html2)
    print('regimes', len(pr), 'weeks', len(pw), 'day patterns', len(pd), 'white zones', len(wz))
    for m, c in levels.items():
        tot = sum(c.values())
        print('main rule', m, 'sides', tot, {['?', 'loose', 'mixed', 'strict'][k]: '%d%%' % round(100 * v / tot) for k, v in sorted(c.items())})
    print('data block %.0f KB, page %.0f KB' % (len(blob) / 1024, len(html2.encode('utf-8')) / 1024))


if __name__ == '__main__':
    main()
