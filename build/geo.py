"""Shared pieces: read the map's own bundle out of site/index.html, and put things on curb sides.

A curb side in the map is (line, sign): `line` indexes the bundle's street segments (each one a
city centreline CNN) and `sign` is +1 for the right-hand side walking the segment in the order its
points are stored, -1 for the left. Everything the build adds is keyed to those sides.
"""
import csv, gzip, io, json, math, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, 'data', 'raw')
SITE = os.path.join(ROOT, 'site', 'index.html')
if not os.path.exists(SITE):                     # the GitHub repo keeps the page at its root
    SITE = os.path.join(ROOT, 'index.html')
MX = 111320 * math.cos(math.radians(37.76))
MY = 110950.0


def raw(name):
    p = os.path.join(RAW, name)
    if name.endswith('.json.gz'):
        with gzip.open(p, 'rt', encoding='utf-8') as f:
            return json.load(f)
    if name.endswith('.csv.gz'):
        with gzip.open(p, 'rt', encoding='utf-8', newline='') as f:
            return list(csv.DictReader(f))
    raise ValueError(name)


def read_bundle(path=SITE):
    html = open(path, encoding='utf-8').read()
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


def decode(a, o, scale=1e6):
    out, x, y = [], 0, 0
    for i in range(0, len(a), 2):
        x += a[i]; y += a[i + 1]
        out.append((o[0] + x / scale, o[1] + y / scale))
    return out


BUNDLE = os.path.join(ROOT, 'data', 'bundle.json')


class Bundle:
    def __init__(self, path=None):
        if path is None:
            path = BUNDLE if os.path.exists(BUNDLE) else SITE
        D = self.D = json.load(open(path, encoding='utf-8')) if path.endswith('.json') else read_bundle(path)
        o = D['o']
        self.lines = [decode(a, o) for a in D['L']]
        self.cnn = D['cnn']
        self.line_of_cnn = {c: i for i, c in enumerate(self.cnn)}
        self.side_of = {}                                    # (line, sign) -> side index
        for i, (ln, sg) in enumerate(zip(D['sl'], D['sg'])):
            self.side_of[(ln, sg)] = i
        self.nsides = len(D['sl'])
        # a coarse grid over segment points for nearest-segment lookups
        self.grid = {}
        for ln, c in enumerate(self.lines):
            seen = set()
            for k in range(len(c) - 1):
                for t in (0, 0.25, 0.5, 0.75, 1):
                    x = c[k][0] + (c[k + 1][0] - c[k][0]) * t
                    y = c[k][1] + (c[k + 1][1] - c[k][1]) * t
                    key = (int(x * 1000), int(y * 1000))
                    if key not in seen:
                        seen.add(key)
                        self.grid.setdefault(key, []).append(ln)

    def candidates(self, lon, lat):
        kx, ky = int(lon * 1000), int(lat * 1000)
        out = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                out.update(self.grid.get((kx + dx, ky + dy), ()))
        return out

    def where(self, ln, lon, lat):
        """Distance in metres from the point to segment `ln`, the side it is on (+1 right, -1 left),
        and how far along the segment (0..1) its foot falls."""
        c = self.lines[ln]
        best = (1e18, 0, 0.0)
        total = sum(math.hypot((c[k + 1][0] - c[k][0]) * MX, (c[k + 1][1] - c[k][1]) * MY) for k in range(len(c) - 1)) or 1
        run = 0.0
        for k in range(len(c) - 1):
            ax, ay = (c[k][0] - lon) * MX, (c[k][1] - lat) * MY
            bx, by = (c[k + 1][0] - lon) * MX, (c[k + 1][1] - lat) * MY
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            t = max(0.0, min(1.0, (-ax * dx - ay * dy) / l2)) if l2 else 0.0
            px, py = ax + t * dx, ay + t * dy
            d = math.hypot(px, py)
            seg = math.sqrt(l2)
            if d < best[0]:
                cross = dx * (-ay) - dy * (-ax)          # direction x (point - a); negative = point on the right
                best = (d, -1 if cross > 0 else 1, (run + t * seg) / total)
            run += seg
        return best

    def nearest(self, lon, lat, maxd=40.0):
        best = None
        for ln in self.candidates(lon, lat):
            d, sg, f = self.where(ln, lon, lat)
            if d <= maxd and (best is None or d < best[1]):
                best = (ln, d, sg, f)
        return best

    def heading(self, ln):
        c = self.lines[ln]
        return math.atan2((c[-1][1] - c[0][1]) * MY, (c[-1][0] - c[0][0]) * MX)


ABBR = {'AV': 'AVE', 'AVENUE': 'AVE', 'STREET': 'ST', 'BL': 'BLVD', 'BOULEVARD': 'BLVD', 'TE': 'TER', 'TERRACE': 'TER',
        'WY': 'WAY', 'PZ': 'PLZ', 'PLAZA': 'PLZ', 'DRIVE': 'DR', 'PLACE': 'PL', 'COURT': 'CT', 'LANE': 'LN', 'ROAD': 'RD',
        'CIRCLE': 'CIR', 'ALLEY': 'ALY', 'HY': 'HWY', 'HIGHWAY': 'HWY', 'EX': 'EXPY', 'WK': 'WALK'}


def norm_street(s):
    s = re.sub(r'[^A-Z0-9 ]', ' ', (s or '').upper())
    w = s.split()
    if w and w[-1] in ABBR:
        w[-1] = ABBR[w[-1]]
    w = [re.sub(r'^(\d)(ST|ND|RD|TH)$', r'0\1\2', x) for x in w]     # 7TH -> 07TH, as the centreline file spells it
    return ' '.join(w)


class Addresses:
    """House number + street name -> (centreline line index, side sign), from the city's address ranges."""

    def __init__(self, bundle, streets):
        self.b = bundle
        self.by_name = {}
        for s in streets:
            try:
                cnn = int(float(s['cnn']))
            except (TypeError, ValueError):
                continue
            ln = bundle.line_of_cnn.get(cnn)
            if ln is None:
                continue
            g = (s.get('line') or {}).get('coordinates') or []
            if len(g) < 2:
                continue
            # does the bundle store this segment in the same direction the city digitised it?
            c = bundle.lines[ln]
            same = math.hypot(c[0][0] - g[0][0], c[0][1] - g[0][1]) <= math.hypot(c[0][0] - g[-1][0], c[0][1] - g[-1][1])
            rsign = 1 if same else -1
            rng = []
            for side, sign in (('rt', rsign), ('lf', -rsign)):
                try:
                    a, z = int(float(s[side + '_fadd'])), int(float(s[side + '_toadd']))
                except (TypeError, ValueError, KeyError):
                    continue
                if a == 0 and z == 0:
                    continue
                rng.append((min(a, z), max(a, z), a % 2, sign))
            if rng:
                self.by_name.setdefault(norm_street(s['streetname']), []).append((ln, rng))

    def find(self, number, street):
        segs = self.by_name.get(norm_street(street))
        if not segs:
            return None
        hit = None
        for ln, rng in segs:
            for lo, hi, par, sign in rng:
                if lo <= number <= hi and number % 2 == par:
                    return ln, sign
                if lo - 2 <= number <= hi + 2 and hit is None:      # just past the range: keep as a fallback
                    hit = (ln, sign if number % 2 == par else -sign)
        return hit


LOC = re.compile(r'^\s*(\d+)[A-Z]?\s+(.+?)\s*$')


def parse_location(s):
    m = LOC.match((s or '').upper())
    if not m:
        return None
    return int(m.group(1)), m.group(2)
