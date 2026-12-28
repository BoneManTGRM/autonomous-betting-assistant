"""Offline evidence adapter. External authentication of manifest, origins and receipts required."""
import json, math, sys
from datetime import datetime, timedelta, timezone

def utc(s):
    t = datetime.fromisoformat(s)
    check(t.utcoffset() == timedelta(0))
    return t

def check(ok):
    if not ok:
        raise ValueError('incomplete or contradictory evidence')

def positive(v):
    return type(v) in (int, float) and math.isfinite(v) and (v > 1)

def validate(s, observations, origins, receipts):
    legs = s['legs']
    check(2 <= len(legs) <= 4 and len(set((l['game'] for l in legs))) == len(legs))
    check(len(set((t for l in legs for t in l['teams']))) == 2 * len(legs))
    for l in legs:
        check(len(l['teams']) == 2 and l['market'] and l['side'] and l['selection_id'] and (l['line'] % 1 == 0.5))
    start = min((utc(l['start']) for l in legs))
    check(s.get('minutes', 30) in (30, 35))
    clock = start - timedelta(minutes=s.get('minutes', 30))
    check(s['book'] and s['rules'] and s['ticket_id'] and s['model'] and s['currency'] and (s['stake'] > 0))
    check(utc(s['locked']) <= clock and receipts[s['lock_id']] == s)
    check(len(observations) == 4)
    expected = {k: s[k] for k in ('ticket_id', 'book', 'rules', 'legs', 'currency', 'stake')}
    roots = []
    prices = []
    for dt in [0, 300]:
        t = clock + timedelta(seconds=dt)
        pair = [q for q in observations if utc(q['at']) == t]
        check(len(pair) == 2)
        r = {origins[q['provider']] for q in pair}
        check(len(r) == 2 and all(r))
        roots.append(r)
        for q in pair:
            check(q['ticket'] == expected and q['kind'] == 'book_combined_quote' and (q['active'] is True))
            check(q['receipt_id'] and receipts[q['receipt_id']] == q and positive(q['decimal']))
            check(0 <= (t - utc(q['observed'])).total_seconds() <= 5)
        check(pair[0]['decimal'] == pair[1]['decimal'])
        prices.append(pair[0]['decimal'])
    check(roots[0] == roots[1] and len({q['receipt_id'] for q in observations}) == 4)
    return prices

def qualify(s, quotes, origins, receipts):
    early, late = validate(s, quotes, origins, receipts)
    vals = [s[k] for k in ('direct', 'offset', 'lower')]
    check(all((type(v) in (int, float) and 0 <= v <= 1 for v in vals)))
    p = min(vals)
    return dict(p=p, quote=early, delayed=late, eligible=p >= 0.8 and late >= early - 0.020000001 and (p * (1 + 0.8 * (early - 1.02)) >= 1.105) and (p * (1 + 0.8 * (late - 1)) >= 1.105))

def rank(batch, origins, receipts):
    candidates = []
    for s, q in batch:
        out = qualify(s, q, origins, receipts)
        candidates.append((out['p'] * (1 + 0.8 * (out['quote'] - 1.02)) - 1.005, s['ticket_id'], out))
    check(len({s['ticket_id'] for s, q in batch}) == len(batch))
    check(len({min((utc(l['start']) for l in s['legs'])) for s, q in batch}) == 1)
    preferred = [c for c in candidates if c[0] >= 0.1 and c[2]['p'] >= 0.8]
    return max(preferred, key=lambda x: x[:2]) if preferred else None

def rollover(history):
    cash = 1.0
    end = None
    seen = set()
    for step in history:
        check(cash > 0 and step['game'] not in seen and (step['confirmed'] is True))
        seen.add(step['game'])
        d = utc(step['decision'])
        f = utc(step['filled'])
        t = utc(step['settled'])
        check((end is None or end < d) and (f - d).total_seconds() == 300 and (f < utc(step['start']) < t))
        check(positive(step['price']) and positive(step['initial']) and (step['price'] >= step['initial'] - 0.020000001))
        check(type(step['won']) == bool)
        cash *= 0.995 + 0.8 * (step['price'] - 1) if step['won'] else -0.005
        end = t
    check(2 <= len(history) <= 4)
    return cash - 1
if __name__ == '__main__':
    data = json.load(open(sys.argv[1]))
    print(json.dumps(dict(status='STRUCTURAL CHECK ONLY', selection=rank(data['batch'], data['origins'], data['receipts']))))
