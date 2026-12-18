"""Print what the map will say for a few well-known blocks, both sides: a quick sanity check after a rebuild."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo

STATES = ['free', 'limit', 'meter', 'no parking', 'loading']
BLOCKS = [('MISSION ST', '19TH ST', '20TH ST'), ('VALENCIA ST', '18TH ST', '19TH ST'), ('LIBERTY ST', 'VALENCIA ST', 'GUERRERO ST'),
          ('GUERRERO ST', '19TH ST', 'CUMBERLAND ST'), ('CHESTNUT ST', 'FILLMORE ST', 'STEINER ST'), ('IRVING ST', '09TH AVE', '10TH AVE'),
          ('POLK ST', 'BUSH ST', 'SUTTER ST'), ('24TH ST', 'NOE ST', 'SANCHEZ ST'), ('HYDE ST', 'GREEN ST', 'UNION ST')]


def main():
    b = geo.Bundle()
    D = b.D
    C = {int(k): v for k, v in json.load(open(os.path.join(geo.ROOT, 'data', 'curbs.json'))).items()}
    G = json.load(open(os.path.join(geo.ROOT, 'data', 'danger.json')))
    for name, f, t in BLOCKS:
        for ln in range(len(D['cnn'])):
            if D['names'][D['bn'][ln]].upper() != name or D['bf'][ln] < 0 or D['bt'][ln] < 0:
                continue
            if {D['strs'][D['bf'][ln]].upper(), D['strs'][D['bt'][ln]].upper()} != {f, t}:
                continue
            for sg in (1, -1):
                i = b.side_of.get((ln, sg))
                if i is None:
                    print('%-12s %s-%s  sign %+d: no side' % (name, f, t, sg))
                    continue
                x = C.get(i)
                tue = ''.join(str(v) for v in x['tl'][1]) if x else '-'
                rule = '%s %s lim %s mlim %s rpp %s rate %s' % (x['src'], STATES[x['tl'][1][24]], x['lim'], x['mlim'], x['rpp'], x['rate']) if x else 'no rules'
                print('%-12s %s-%s %-9s %s' % (name, f, t, D['compass'][D['sc'][i]], rule))
                pc = lambda v: '-' if v is None else '%.0f%%' % (100 * v)
                print('     Tue %s   meter %s  limit %s  sweep %s' % (tue, pc(G['mt_p'][i]), pc(G['lm_p'][i]), pc(G['sw_p'][i])))


if __name__ == '__main__':
    main()
