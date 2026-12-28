import numpy as np, pandas as pd

def inputs():
    g = pd.read_csv('legs761.csv', index_col=0).query('clock==35')
    fair = pd.read_csv('fair764.csv').set_index(['pk', 'market', 'line'])
    g = g.join(fair, on=['pk', 'market', 'line'])
    g['pitch'] = np.where(g.side == 'a', g.probA, 1 - g.probA)
    c = pd.read_csv('forecasts763.csv', index_col=0)
    for side in 'ab':
        for k in ['pitch', 'market', 'line', 'side', 'pk']:
            c[side + k] = c[side].map(g[k])
    c['baseball'] = c.apitch * c.bpitch
    c['market'] = c.aprob * c.bprob
    c['hybrid'] = (c.baseball + c.market + c.joint) / 3
    c['distance'] = (c.baseball - c.market).abs()
    c['repair'] = np.minimum(c.hybrid, c.blend) - 0.35 * c.distance - 0.02
    c['hurdle'] = 1 + (1.105 / c.repair - 1) / 0.8
    c['stress_price'] = 1 + 0.95 * ((c.aprice - 0.02) * (c.bprice - 0.02) - 1)
    c['viable'] = (c.repair >= 0.8) & (c.stress_price >= c.hurdle)
    c['family'] = [' + '.join(sorted([a, b])) for a, b in zip(c.amarket, c.bmarket)]
    return (g, c)

def select(c):
    rows = []
    for s, h in c.groupby('start'):
        base = h[h.swaps <= 1].worst.idxmax()
        u = h.dropna(subset=['baseball'])
        for name in ['762', 'baseball', 'market', 'hybrid', 'repair', 'strict']:
            if name == '762':
                i = base
            elif name == 'strict':
                t = u[u.viable]
                i = None if t.empty else t.repair.idxmax()
            elif u.empty:
                i = None
            elif name == 'baseball':
                i = u.baseball.idxmax()
            elif name == 'market':
                i = u.market.idxmax()
            elif name == 'hybrid':
                i = (u.hybrid * (0.2 + 0.8 * u.issue)).idxmax()
            else:
                old = h.loc[base]
                allowed = u[u.a.isin([old.a, old.b]) | u.b.isin([old.a, old.b])]
                if allowed.empty:
                    i = None
                else:
                    score = allowed.repair * (0.2 + 0.8 * allowed.stress_price) + 0.3 * allowed.repair
                    i = score.idxmax()
                    if base in score.index and score[i] < score[base] + 0.03:
                        i = base
            rows.append([s, name, i])
    return pd.DataFrame(rows, columns=['start', 'model', 'id'])

def run():
    g, c = inputs()
    c.to_csv('grid.csv', index_label='id')
    f = c.groupby('family').agg(tickets=('issue', 'size'), covered=('baseball', 'count'), max_p=('repair', 'max'), qualified=('viable', 'sum'))
    f.to_csv('families764.csv')
    a = select(c).merge(c.reset_index(names='id'), on=['start', 'id'], how='left')
    a.to_csv('frozen.csv', index=False)
    lab = pd.read_csv('counterfactual.csv')
    assert c[['a', 'b', 'start']].equals(lab[['a', 'b', 'start']])
    a['won'] = a.id.map(lab.won)
    a['net'] = a.id.map(lab.net)
    a.to_csv('results764.csv', index=False)
    print('covered', c.baseball.count(), 'families', len(f), 'max guard', c.repair.max(), 'viable', c.viable.sum())
    print(a.groupby('model').agg(picks=('id', 'count'), graded=('net', 'count'), wins=('net', lambda x: sum(x > 0)), roi=('net', 'mean'), all_scored=('won', 'mean')))
    p = a.pivot(index='start', columns='model', values='net').drop(columns='strict').dropna()
    print('common', len(p), p.mean(), (p > 0).sum())
    rows = []
    for r in a.dropna(subset=['id']).itertuples():
        x, y = (g.loc[r.a], g.loc[r.b])
        flags = []
        if not x.available or not y.available:
            flags.append('price')
        if not np.isfinite(r.won):
            flags.append('score')
        if x.win == 0:
            flags.append('A')
        if y.win == 0:
            flags.append('B')
        u = c[(c.start == r.start) & (c.a.isin([r.a, r.b]) | c.b.isin([r.a, r.b]))]
        oracle = lab.loc[u.index].net.gt(0).any()
        rows.append([r.start, r.model, r.id, ' '.join(flags) or 'win', r.net, oracle, r.distance, r.fill, r.repair, r.issue, r.hurdle])
    z = pd.DataFrame(rows, columns='start model id reason net hindsight_winner disagreement availability guard issue minimum'.split())
    z.to_csv('failure764.csv', index=False)
    print(z[(z.model == '762') & (z.net < 0)][['reason', 'hindsight_winner', 'disagreement', 'availability']])
if __name__ == '__main__':
    run()
