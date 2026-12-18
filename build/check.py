"""Gate before publishing: does the rebuilt page look like a complete build?

Run:  py -I build/check.py [--prev old-index.html]

Checks the data block inside the page: it parses, the ticket window is 365 days and recent, and nothing shrank
badly against the previous page (a source that answered with half its rows, say). The previous page defaults to
the last committed index.html when this runs inside the git repo. Exits 1 with the reasons on any failure, so the
GitHub Action stops before it commits.
"""
import argparse, datetime, json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo

FLOOR = {'tickets': 0.6, 'size': 0.85, 'sides': 0.9, 'white': 0.8}   # share of the previous page's value that must remain


def data(html):
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    if not m:
        raise SystemExit('check: no data block in the page')
    return json.loads(m.group(1))


def previous(path):
    if path:
        return open(path, encoding='utf-8').read()
    try:
        return subprocess.run(['git', 'show', 'HEAD:index.html'], cwd=geo.ROOT, capture_output=True, check=True,
                              encoding='utf-8').stdout
    except (OSError, subprocess.CalledProcessError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prev', default='')
    a = ap.parse_args()
    html = open(geo.SITE, encoding='utf-8').read()
    m = data(html)['meta']
    t = m['tickets']
    bad = []
    frm, to = datetime.date.fromisoformat(t['from']), datetime.date.fromisoformat(t['to'])
    if (to - frm).days != 364:
        bad.append('ticket window %s..%s is not 365 days' % (frm, to))
    if (datetime.date.today() - to).days > 45:
        bad.append('ticket window ends %s, more than 45 days ago: the citation feed may have stalled' % to)
    if len(t['gaps']) > 30:
        bad.append('%d days missing from the citation feed' % len(t['gaps']))
    for k in ('sweep', 'meter', 'limit', 'white'):
        if not t['counts'].get(k):
            bad.append('no %s tickets placed' % k)
    old = previous(a.prev)
    if old:
        o = data(old)['meta']
        for k in ('sweep', 'meter', 'limit', 'white'):
            if t['counts'][k] < FLOOR['tickets'] * o['tickets']['counts'][k]:
                bad.append('%s tickets fell from %d to %d' % (k, o['tickets']['counts'][k], t['counts'][k]))
        if m['curb']['sides'] < FLOOR['sides'] * o['curb']['sides']:
            bad.append('curb sides with rules fell from %d to %d' % (o['curb']['sides'], m['curb']['sides']))
        if m['white']['zones'] < FLOOR['white'] * o['white']['zones']:
            bad.append('white zones fell from %d to %d' % (o['white']['zones'], m['white']['zones']))
        if len(html) < FLOOR['size'] * len(old):
            bad.append('page shrank from %d to %d bytes' % (len(old), len(html)))
        print('previous: tickets %s..%s %s, curb sides %d, white zones %d, %d bytes' % (
            o['tickets']['from'], o['tickets']['to'], o['tickets']['counts'], o['curb']['sides'], o['white']['zones'], len(old)))
    else:
        print('previous: none found, absolute checks only')
    print('new:      tickets %s..%s %s, curb sides %d, white zones %d, %d bytes, %d feed gaps' % (
        t['from'], t['to'], t['counts'], m['curb']['sides'], m['white']['zones'], len(html), len(t['gaps'])))
    if bad:
        print('CHECK FAILED:\n  ' + '\n  '.join(bad))
        sys.exit(1)
    print('check passed')


if __name__ == '__main__':
    main()
