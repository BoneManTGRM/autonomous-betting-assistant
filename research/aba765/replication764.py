"""Post-hoc check for recurring away +2.5 legs outside the original ticket pool."""
import pandas as pd, numpy as np
from itertools import combinations

def run():
    sch = pd.read_csv('schedule.csv', parse_dates=['start_time'])

    def frame(f):
        d = pd.read_parquet(f + '.parquet')
        d = d[(d.market == 'run line') & (d.line == -2.5) & d.early].copy() if f == 'quotes' else d[(d.market == 'run line') & (d.line == -2.5)].copy()
        for k in ['home', 'away']:
            d[k] = d[k + '_team'].str.lower().str.replace('[^a-z]', '', regex=True).str.replace('oaklandathletics', 'athletics').str.replace('sacramentoathletics', 'athletics')
        d = d.merge(sch, on=['start_time', 'home', 'away'], validate='m:1').drop_duplicates(['pk', 'book'], keep=False)
        assert ((d.start_time - d.older).dt.total_seconds() - (1800 if f == 'quotes' else 2100)).between(0, 300).all()
        return d
    d = frame('prior')
    rows = []
    for start, h in d.groupby('start_time'):
        pool = []
        for book, b in h.groupby('book'):
            for x, y in combinations(b.itertuples(), 2):
                if len({x.hc, x.ac, y.hc, y.ac}) == 4:
                    pool.append([x.b * y.b, book, x.pk, y.pk, x.b, y.b, x.date])
        if pool:
            rows.append([start] + max(pool))
    a = pd.DataFrame(rows, columns='start issue book game1 game2 price1 price2 date'.split())
    scores = pd.read_csv('scores.csv').set_index('pk')
    late = frame('quotes').set_index(['pk', 'book']).b
    for k in ['1', '2']:
        a['late' + k] = [late.get((p, b), np.nan) for p, b in zip(a['game' + k], a.book)]
        a['won' + k] = a['game' + k].map((scores.h9 - scores.a9 < 2.5).astype(float).where(scores.agrees & scores.h9.eq(scores.h9_retro) & scores.a9.eq(scores.a9_retro)))
    ok = (a.late1 >= a.price1 - 0.020000001) & (a.late2 >= a.price2 - 0.020000001)
    a['won'] = a.won1 * a.won2
    a['net'] = np.where(ok & a.won.notna(), np.where(a.won == 1, 0.8 * (a.late1 * a.late2 - 1), -1) - 0.005, np.nan)
    z = pd.read_csv('results764.csv', parse_dates=['start'])
    z = z[z.model == '762']
    dup = (z.aline == -2.5) & (z.bline == -2.5) & (z.aside == 'b') & (z.bside == 'b') & (z.amarket == 'run line') & (z.bmarket == 'run line')
    print('benchmark repeated', z[dup].net.count(), (z[dup].net > 0).sum(), z[dup].net.mean())
    a['subset'] = np.where(a.start.isin(z.start), 'overlap', 'other')
    a.to_csv('road.csv', index=False)
    print(a.groupby('subset').agg(picks=('net', 'size'), grades=('net', 'count'), wins=('net', lambda x: sum(x > 0)), roi=('net', 'mean'), all_scores=('won', 'mean')))
if __name__ == '__main__':
    run()
