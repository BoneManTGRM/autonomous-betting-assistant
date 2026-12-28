import numpy as np, pandas as pd

def run():
    keys = sorted(pd.read_csv('player_rates.csv').pk.unique())
    x = np.memmap('paths764.bin', dtype=np.uint8, mode='r', shape=(len(keys), 5000, 6))
    import csv
    file = open('fair764.csv', 'w')
    rows = csv.writer(file)
    rows.writerow('pk market line probA fairA fairB'.split())
    for pk, z in zip(keys, x):
        z = z.astype(np.int16)
        for j, prefix in enumerate(['1st inning ', '1st half ', '']):
            a, h = z[:, 2 * j:2 * j + 2].T
            for market, d, lo, hi in [('total runs', a + h, 0, 23), ('run line', a - h, -13, 13), ('home total', h, 0, 16), ('away total', a, 0, 16)]:
                c = np.bincount(np.clip(d - lo + 1, 0, hi - lo + 2), minlength=hi - lo + 3).cumsum()[1:-1]
                for k, v in enumerate(c):
                    p = (v + 0.5) / (len(d) + 1)
                    if market != 'run line':
                        p = 1 - p
                    rows.writerow([pk, prefix + market, lo + k + 0.5, p, 1 / p, 1 / (1 - p)])
    file.close()
if __name__ == '__main__':
    run()
