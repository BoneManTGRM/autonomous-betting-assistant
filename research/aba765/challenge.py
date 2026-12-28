from compete import inputs
from itertools import combinations, product
import pandas as pd, numpy as np

def stress(a, g):
    rows = []
    for r in a[a.id.notna()].itertuples():
        h = g.loc[[r.a, r.b]]
        for age, slip, margin, block in product([300, 30, 5], [0, 0.01, 0.03], [0, 0.05, 0.15], [False, True]):
            price = (h.paid - slip).prod(skipna=False)
            ok = (h.paid - slip >= h.price - 0.020000001).all() and h[['age', 'age_late']].max().max() <= age and np.isfinite(r.won) and (not (block and r.amarket != r.bmarket))
            net = (0.8 * (1 - margin) * (price - 1) if r.won else -1) - 0.005 if ok else np.nan
            rows.append([r.start, r.model, age, slip, margin, block, net])
    d = pd.DataFrame(rows, columns='start model age slip margin block net'.split())
    t = d.groupby(['model', 'age', 'slip', 'margin', 'block']).net.agg(n='count', wins=lambda s: (s > 0).sum(), roi='mean')
    t.to_csv('adversary.csv')
    print(t.loc['762', 300, 0.0])

def warning(a):
    b = a[a.model == '762'].copy()
    b['risk'] = (1 - b.apitch) * (1 - b.bpitch)
    b['cutoff'] = pd.to_datetime(b.date) - pd.Timedelta(days=2)
    b['threshold'] = [b.loc[pd.to_datetime(b.date) <= cut, 'risk'].quantile(0.8) for cut in b.cutoff]
    b['alarm'] = b.risk > b.threshold
    b.to_csv('warnings.csv', index=False)
    print('alarm', b.groupby('alarm').net.agg(n='count', wins=lambda s: (s > 0).sum(), roi='mean'))
    s = b.dropna(subset=['net', 'risk'])
    print('risk', s.groupby(s.net > 0).risk.mean())

def chains():
    g = pd.read_csv('leg_index.csv', index_col=0)
    f = pd.read_csv('fair764.csv').set_index(['pk', 'market', 'line'])
    g = g.join(f, on=['pk', 'market', 'line'])
    g['pitch'] = np.where(g.side == 'a', g.probA, 1 - g.probA)
    pool = {}
    for key, h in g.groupby(['pk', 'book']):
        v = h.dropna(subset=['pitch'])
        if v.empty:
            continue
        pool[key] = v.pitch.idxmax()
    rows = []
    for path in pd.read_csv('paths.csv').itertuples():
        for mode in ('keep', 'pitch', 'guard'):
            pot = 1.0
            status = 'win'
            trace = []
            for i in map(int, path.ids.split()):
                r = g.loc[i]
                k = pool.get((r.pk, r.book), i) if mode == 'pitch' else i
                leg = g.loc[k]
                assert leg.start_time == r.start_time
                if mode == 'guard' and (pd.isna(leg.pitch) or min(leg.pitch, leg.low) * (0.184 + 0.8 * leg.price) < 1.105):
                    status = 'exit' if trace else 'pass'
                    break
                trace.append(str(k))
                if not leg.ok:
                    status = 'missing'
                    pot = np.nan
                    break
                pot *= 1 + leg.net
                if not leg.win:
                    status = 'loss'
                    break
            rows.append([path.start, path.n, mode, status, ' '.join(trace), pot - 1 if trace else np.nan])
    x = pd.DataFrame(rows, columns='start n mode status trace net'.split())
    x.to_csv('chain764.csv', index=False)
    print(x.groupby(['mode', 'n']).net.agg(n='count', wins=lambda s: (s > 0).sum(), roi='mean'))

def triples(g):
    rows = []
    for (start, book), h in g.dropna(subset=['pitch']).groupby(['start_time', 'book']):
        legs = h.sort_values('pitch', ascending=False).drop_duplicates('pk')
        for t in combinations(legs.itertuples(), 3):
            if len({k for i in t for k in (i.hc, i.ac)}) != 6:
                continue
            p = np.prod([i.pitch for i in t])
            price = np.prod([i.price for i in t])
            rows.append([start, book, ' '.join((str(i.Index) for i in t)), p, price, p * (0.2 + 0.8 * price) - 1.005])
    d = pd.DataFrame(rows, columns='start book ids p issue ev'.split())
    v = d.loc[d.groupby('start').p.idxmax()].copy()

    def grade(ids):
        l = g.loc[list(map(int, ids.split()))]
        if not l.available.all() or l.win.isna().any():
            return np.nan
        return (0.8 * (l.paid.prod() - 1) if l.win.all() else -1) - 0.005
    v['net'] = v.ids.map(grade)
    v.to_csv('triples.csv', index=False)
    print('triples', len(d), len(v), v.net.count(), (v.net > 0).sum(), v.net.mean())
if __name__ == '__main__':
    g, c = inputs()
    a = pd.read_csv('results764.csv')
    warning(a)
    stress(a, g)
    triples(g)
    del g, c
    chains()
