"""Create simulation inputs independently of sportsbook quotes and scores."""
import pandas as pd, numpy as np

def group(x):
    return 0 if x in ['FF', 'SI', 'FC', 'FA'] else 1 if x in ['SL', 'ST', 'CU', 'KC'] else 2

def build():
    c = pd.read_csv('player_rates.csv')
    assert c.lead.min() >= 2100
    b = pd.read_csv('batter.csv')
    p = pd.read_csv('pitcher.csv')
    for x in [b, p]:
        x['family'] = x.pitch_type.map(group)

    def quality(x):
        x = x.copy()
        x['excess'] = (x.est_woba.fillna(0.316) - 0.316) * x.pa
        t = x.groupby(['player_id', 'family'])[['excess', 'pa']].sum()
        return (t.excess / (t.pa + 110)).to_dict()
    bat = quality(b)
    arm = quality(p)
    mix = p.groupby(['player_id', 'family']).pitches.sum().to_dict()
    load = pd.read_csv('context.csv').set_index(['gid', 'home']).load.to_dict()
    with open('input764.txt', 'w') as f:
        for pk, h in c.groupby('pk'):
            assert sorted(h.top_bot) == [0, 1]
            print(pk, file=f)
            for r in h.sort_values('top_bot').itertuples():
                w = np.array([mix.get((r.pitcher, j), 0) for j in range(3)]) + np.array([25, 16, 9])
                print(*list(w / w.sum()), np.clip((load.get((pk, r.top_bot), 120) - 120) / 3000, -0.03, 0.05), file=f)
                for i in range(1, 10):
                    k = getattr(r, 'l' + str(i))
                    print(*[bat.get((k, j), 0) for j in range(3)], *[arm.get((r.pitcher, j), 0) for j in range(3)], file=f)
if __name__ == '__main__':
    build()
