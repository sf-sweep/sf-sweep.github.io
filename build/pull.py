"""Pull the city datasets the map is built from into data/raw/.

Run:  py -I build/pull.py [--only streets,white,...] [--from 2025-12-11 --to 2026-12-10]

Without --from/--to the 12-month ticket window rolls forward on its own (build/window.py) and is saved to
data/raw/WINDOW.json for the later steps.

Everything comes from DataSF (data.sf.gov, formerly data.sfgov.org). No key is needed;
requests are paged and gzip-saved so a re-run only costs a few minutes.
"""
import argparse, csv, gzip, io, json, os, sys, time, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import window

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, 'data', 'raw')
API = 'https://data.sf.gov/resource/'

# Citations that measure enforcement of the rules this map shows.
VIOLATIONS = {
    'TRC7.2.22': 'sweep',      # STR CLEAN
    'TRC7.2.23A': 'meter',     # METER DTN  (expired meter, downtown)
    'TRC7.2.23B': 'meter',     # MTR OUT DT (expired meter, outside downtown)
    'TRC7.2.20': 'limit',      # RES/OT     (over the time limit in a residential permit area)
    'TRC7.2.30A': 'limit',     # OT PK DT   (over the time limit, downtown)
    'TRC7.2.30B': 'limit',     # OT OUT DT  (over the time limit, outside downtown)
    'TRC7.2.27': 'white',      # WHITE ZONE (parked in a passenger loading zone during its hours)
}
# SFMTA's Digital Curb: every curb zone in the city and every rule on it, by side of street.
CURB = 'https://services.sfmta.com/arcgis/rest/services/DataSF/master/MapServer/'
CURB_POLICIES, CURB_ZONES = '56', '57'


def arc(layer, params, tries=4):
    url = CURB + layer + '/query?' + urllib.parse.urlencode(dict(params, f='json'))
    for k in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=300) as r:
                d = json.loads(r.read())
            if 'error' in d:
                raise RuntimeError(d['error'])
            return d
        except Exception as e:
            if k == tries - 1:
                raise
            print('  retry', k + 1, e, file=sys.stderr)
            time.sleep(5 * (k + 1))


def arc_all(layer, params, out, page=10000, geometry=False):
    """Page through an ArcGIS query (plain or grouped statistics) into one gzip JSON list."""
    rows, off = [], 0
    while True:
        d = arc(layer, dict(params, resultOffset=off, resultRecordCount=page))
        fs = d.get('features', [])
        for f in fs:
            a = f['attributes']
            if geometry and f.get('geometry'):
                a['_g'] = f['geometry'].get('paths') or f['geometry'].get('points')
            rows.append(a)
        off += len(fs)
        print('  %s: %d rows' % (os.path.basename(out), off))
        if len(fs) < page and not d.get('exceededTransferLimit'):
            break
        if not fs:
            break
    with gzip.open(out, 'wt', encoding='utf-8') as f:
        json.dump(rows, f)
    return len(rows)


def get(ds, params, fmt='csv', tries=4):
    url = API + ds + '.' + fmt + '?' + urllib.parse.urlencode(params)
    for k in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=300) as r:
                return r.read()
        except Exception as e:                      # throttled or dropped: back off and retry
            if k == tries - 1:
                raise
            print('  retry', k + 1, e, file=sys.stderr)
            time.sleep(5 * (k + 1))


def paged_csv(ds, params, out, page=100000):
    """Page through a query in a stable order and write one gzip CSV."""
    n, header = 0, None
    with gzip.open(out, 'wt', encoding='utf-8', newline='') as f:
        w = None
        while True:
            p = dict(params, **{'$limit': page, '$offset': n})
            rows = list(csv.reader(io.StringIO(get(ds, p).decode('utf-8'))))
            if not rows:
                break
            if header is None:
                header = rows[0]
                w = csv.writer(f)
                w.writerow(header)
            body = rows[1:]
            w.writerows(body)
            n += len(body)
            print('  %s: %d rows' % (os.path.basename(out), n))
            if len(body) < page:
                break
    return n


def save_json(ds, params, out):
    data = json.loads(get(ds, dict(params, **{'$limit': 200000}), fmt='json'))
    with gzip.open(out, 'wt', encoding='utf-8') as f:
        json.dump(data, f)
    print('  %s: %d rows' % (os.path.basename(out), len(data)))
    return len(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--from', dest='frm', default='')   # both empty: the rolling window (build/window.py)
    ap.add_argument('--to', dest='to', default='')
    ap.add_argument('--only', default='')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    only = set(filter(None, a.only.split(',')))
    want = lambda k: not only or k in only
    if want('citations') or want('citations_white') or want('daily'):   # a ticket pull sets the window
        if not (a.frm and a.to):
            a.frm, a.to = window.auto()
        window.save(a.frm, a.to)
        print('  ticket window %s..%s' % (a.frm, a.to))
    elif not (a.frm and a.to):
        a.frm, a.to = window.load() if os.path.exists(window.PATH) else ('-', '-')
    today = time.strftime('%Y-%m-%d')

    if want('streets'):     # street centrelines with address ranges per side
        save_json('3psu-pn9h', {'$select': 'cnn,streetname,f_st,t_st,classcode,lf_fadd,lf_toadd,rt_fadd,rt_toadd,active,line',
                                '$where': 'active = true'}, os.path.join(RAW, 'streets.json.gz'))
    if want('regs'):        # time limits, RPP areas, no-parking rules, drawn along the curb
        save_json('hi6h-neyh', {'$select': 'objectid,regulation,days,hrs_begin,hrs_end,hrlimit,rpparea1,rpparea2,rpparea3,exceptions,regdetails,length_ft,shape'},
                  os.path.join(RAW, 'regs.json.gz'))
    if want('meters'):      # meter inventory: one row per space, with its centreline id and address
        paged_csv('8vzz-qzz9', {'$select': 'post_id,parking_space_id,active_meter_flag,on_offstreet_type,cap_color,street_name,street_num,street_seg_ctrln_id,blockface_id,pco_beat,latitude,longitude',
                                '$where': "on_offstreet_type = 'ON'", '$order': 'post_id'},
                  os.path.join(RAW, 'meters.csv.gz'))
    if want('policies'):    # meter schedules in force today: paid hours, rates, time limits, tow-away hours
        paged_csv('qq7v-hds4', {'$select': 'postid,dayofweek,starttime,endtime,scheduletype,hourlyrate,timelimitminutes',
                                '$where': "enddate > '%s' and startdate <= '%s' and scheduletype in ('OP','TOW','ALT')" % (today, today),
                                '$order': 'postid,dayofweek,starttime'},
                  os.path.join(RAW, 'policies.csv.gz'))
    if want('census'):      # parking spaces per street segment (both sides), from SFMTA's field census
        save_json('9ivs-nf5y', {'$select': 'cnn,prkg_sply'}, os.path.join(RAW, 'census.json.gz'))
    if want('citations'):   # one row per ticket for the violations above
        codes = ','.join("'%s'" % v for v in VIOLATIONS)
        paged_csv('ab4h-6ztd', {'$select': 'citation_issued_datetime,violation,citation_location,latitude,longitude',
                                '$where': "citation_issued_datetime >= '%sT00:00:00' and citation_issued_datetime < '%sT23:59:59.999' and violation in (%s)" % (a.frm, a.to, codes),
                                '$order': 'citation_number'},
                  os.path.join(RAW, 'citations.csv.gz'), page=200000)
    if want('curb'):        # per blockface: how much curb each rule covers, and when (detailed zones only; driveways included so coverage adds up)
        group = 'BLOCKFACE_ID,STREET_CNN,POLICY_SUPER_CATEGORY,POLICY_CATEGORY,POLICY_SUB_CATEGORY,PAID_PARKING_FLAG,MAX_STAY,MAX_STAY_UNIT,DAYS_OF_WEEK,TIME_START_NUM,TIME_END_NUM,WEEKS_OF_MONTH'
        stats = [{'statisticType': 'sum', 'onStatisticField': 'LENGTH_FT', 'outStatisticFieldName': 'ft'},
                 {'statisticType': 'sum', 'onStatisticField': 'NUM_SPACES', 'outStatisticFieldName': 'sp'},
                 {'statisticType': 'min', 'onStatisticField': 'RATE', 'outStatisticFieldName': 'rlo'},
                 {'statisticType': 'max', 'onStatisticField': 'RATE', 'outStatisticFieldName': 'rhi'},
                 {'statisticType': 'count', 'onStatisticField': 'OBJECTID', 'outStatisticFieldName': 'n'}]
        # the server ignores paging on grouped queries, so split by blockface id prefix until each part fits
        rows, todo = [], list('0123456789abcdef')
        while todo:
            pre = todo.pop(0)
            d = arc(CURB_POLICIES, {'where': "NOT (CURB_START = 0 AND CURB_END >= BLOCKFACE_LENGTH_FT - 1) and BLOCKFACE_ID like '%s%%'" % pre,
                                    'outStatistics': json.dumps(stats), 'groupByFieldsForStatistics': group})
            fs = d.get('features', [])
            if d.get('exceededTransferLimit') or len(fs) >= 10000:
                todo[:0] = [pre + c for c in '0123456789abcdef-']
                continue
            rows += [f['attributes'] for f in fs]
            print('  curb_policies %-4s %6d groups (total %d)' % (pre, len(fs), len(rows)), flush=True)
        with gzip.open(os.path.join(RAW, 'curb_policies.json.gz'), 'wt', encoding='utf-8') as f:
            json.dump(rows, f)
    if want('curbfull'):    # blockface-length default zones: they apply only where no detailed zone sits, so they come separately
        arc_all(CURB_POLICIES, {'where': 'CURB_START = 0 AND CURB_END >= BLOCKFACE_LENGTH_FT - 1',
                                'outFields': 'CURB_ZONE_ID,BLOCKFACE_ID,STREET_CNN,BLOCKFACE_LENGTH_FT,LENGTH_FT,NUM_SPACES,POLICY_SUPER_CATEGORY,POLICY_CATEGORY,POLICY_SUB_CATEGORY,PAID_PARKING_FLAG,MAX_STAY,MAX_STAY_UNIT,DAYS_OF_WEEK,TIME_START_NUM,TIME_END_NUM,WEEKS_OF_MONTH,RATE',
                                'returnGeometry': 'false', 'orderByFields': 'OBJECTID'},
                os.path.join(RAW, 'curb_full.json.gz'))
    if want('curbsides'):   # the first zone of every blockface, with its geometry: puts each blockface on a map curb side
        arc_all(CURB_ZONES, {'where': 'CURB_START = 0', 'outFields': 'BLOCKFACE_ID,STREET_CNN,SIDE_OF_STREET,BLOCKFACE_LENGTH_FT,STREET_NAME,CROSS_STREET_START_NAME,CROSS_STREET_END_NAME',
                             'returnGeometry': 'true', 'outSR': 4326, 'geometryPrecision': 6, 'orderByFields': 'OBJECTID'},
                os.path.join(RAW, 'curb_sides.json.gz'), geometry=True)
    if want('curbsides2'):  # blockfaces that have no zone starting at 0: take all their zones
        have = {r['BLOCKFACE_ID'] for r in json.load(gzip.open(os.path.join(RAW, 'curb_sides.json.gz'), 'rt', encoding='utf-8'))}
        need = sorted({r['BLOCKFACE_ID'] for r in json.load(gzip.open(os.path.join(RAW, 'curb_policies.json.gz'), 'rt', encoding='utf-8'))} - have)
        print('  blockfaces without a first zone:', len(need))
        rows = []
        for k in range(0, len(need), 100):
            d = arc(CURB_ZONES, {'where': 'BLOCKFACE_ID in (%s)' % ','.join("'%s'" % z for z in need[k:k + 100]),
                                 'outFields': 'BLOCKFACE_ID,STREET_CNN,SIDE_OF_STREET,BLOCKFACE_LENGTH_FT,STREET_NAME,CROSS_STREET_START_NAME,CROSS_STREET_END_NAME,CURB_START',
                                 'returnGeometry': 'true', 'outSR': 4326, 'geometryPrecision': 6, 'resultRecordCount': 10000})
            for f in d['features']:
                att = f['attributes']
                att['_g'] = (f.get('geometry') or {}).get('paths')
                rows.append(att)
        with gzip.open(os.path.join(RAW, 'curb_sides2.json.gz'), 'wt', encoding='utf-8') as f:
            json.dump(rows, f)
        print('  curb_sides2.json.gz: %d zones' % len(rows))
    if want('white'):       # passenger loading (white) zones, with every rule on those same zones
        ids = sorted({f['attributes']['CURB_ZONE_ID'] for f in arc(CURB_POLICIES, {
            'where': "POLICY_CATEGORY in ('Passenger Loading','Accessible Passenger Loading')", 'outFields': 'CURB_ZONE_ID',
            'returnDistinctValues': 'true', 'returnGeometry': 'false', 'resultRecordCount': 20000})['features']})
        print('  white zones:', len(ids))
        rows = []
        for k in range(0, len(ids), 150):
            d = arc(CURB_POLICIES, {'where': 'CURB_ZONE_ID in (%s)' % ','.join("'%s'" % z for z in ids[k:k + 150]),
                                    'outFields': 'CURB_ZONE_ID,STREET_NAME,CROSS_STREET_START_NAME,CROSS_STREET_END_NAME,SIDE_OF_STREET,STREET_CNN,LENGTH_FT,NUM_SPACES,CURB_START,CURB_END,POLICY_CATEGORY,POLICY_SUB_CATEGORY,PAID_PARKING_FLAG,DAYS_OF_WEEK,TIME_START_NUM,TIME_END_NUM,MAX_STAY,MAX_STAY_UNIT,RATE,LABEL,CURB_POLICY_PRIORITY',
                                    'returnGeometry': 'true', 'outSR': 4326, 'geometryPrecision': 6})
            for f in d['features']:
                att = f['attributes']
                att['_g'] = (f.get('geometry') or {}).get('paths')
                rows.append(att)
        with gzip.open(os.path.join(RAW, 'white_zones.json.gz'), 'wt', encoding='utf-8') as f:
            json.dump(rows, f)
        print('  white_zones.json.gz: %d policy rows' % len(rows))
    if want('citations_white'):
        paged_csv('ab4h-6ztd', {'$select': 'citation_issued_datetime,violation,citation_location,latitude,longitude',
                                '$where': "citation_issued_datetime >= '%sT00:00:00' and citation_issued_datetime < '%sT23:59:59.999' and violation = 'TRC7.2.27'" % (a.frm, a.to),
                                '$order': 'citation_number'},
                  os.path.join(RAW, 'citations_white.csv.gz'), page=200000)
    if want('daily'):       # every ticket of any kind, by day: finds days missing from the city's feed
        rows = json.loads(get('ab4h-6ztd', {'$select': 'date_trunc_ymd(citation_issued_datetime) as d, violation, count(*) as n',
                                            '$where': "citation_issued_datetime >= '%sT00:00:00' and citation_issued_datetime < '%sT23:59:59.999'" % (a.frm, a.to),
                                            '$group': 'd, violation', '$limit': 500000}, fmt='json'))
        with gzip.open(os.path.join(RAW, 'daily.json.gz'), 'wt', encoding='utf-8') as f:
            json.dump(rows, f)
        print('  daily.json.gz: %d rows' % len(rows))
    with open(os.path.join(RAW, 'PULLED.txt'), 'a', encoding='utf-8') as f:
        f.write('%s pulled %s citations %s..%s\n' % (time.strftime('%Y-%m-%d %H:%M'), ','.join(sorted(only)) or 'all', a.frm, a.to))


if __name__ == '__main__':
    main()
