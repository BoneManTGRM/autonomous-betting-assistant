"""Verify externally signed normalized records against separately provisioned public keys."""
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from evidence import *
from pathlib import Path

def encode(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()

def verify(bundle, trust, lengths=(2,)):
    records = []
    roots = {}
    pubs = set()
    roles = set()
    for envelope in bundle:
        who = envelope['issuer']
        meta = trust[who]
        r = envelope['record']
        role = meta['role']
        key = bytes.fromhex(meta['public'])
        Ed25519PublicKey.from_public_bytes(key).verify(bytes.fromhex(envelope['signature']), encode([who, role, r]))
        pubs.add(key)
        roles.add(role)
        if role == 'quote':
            check(r['provider'] == who)
            roots[who] = meta['origin']
        records.append((role, r))
    check(roles == {'lock', 'quote', 'result'} and len(pubs) == 4 and (len({e['issuer'] for e in bundle}) == 4))
    s, = [r for role, r in records if role == 'lock']
    result, = [r for role, r in records if role == 'result']
    quotes = [r for role, r in records if role == 'quote']
    check(len(roots) == 2 and len(set(roots.values())) == 2)
    check(s['minutes'] == 35 and len(s['legs']) in lengths and (s['type'] == 'R') and (s['stake'] == 1) and s['schedule'])
    check(all((utc(i['start']).year >= 2027 for i in s['legs'])))
    check(len({i['start'] for i in s['legs']}) == 1)
    check(s['lock_id'] not in {q['receipt_id'] for q in quotes})
    early, late = validate(s, quotes, roots, {s['lock_id']: s, **{q['receipt_id']: q for q in quotes}})
    check(result['ticket'] == quotes[0]['ticket'] and result['price'] == late and (result['settled'] is True))
    check(utc(result['time']) > max((utc(i['start']) for i in s['legs'])))
    check(type(result['won']) is bool)
    vals = [s[k] for k in ('direct', 'offset', 'lower', 'negative', 'positive', 'shock', 'weakest')]
    check(all((type(p) in (int, float) and 0 <= p <= 1 for p in vals)))
    p = min(vals)
    accepted = p >= 0.8 and p * (1 + 0.8 * (early - 1.02)) >= 1.105 and (late >= early - 0.020000001) and (p * (1 + 0.8 * (late - 1)) >= 1.105)
    return dict(price=late, probability=p, eligible=accepted, net=((late - 1) * 0.8 - 0.005 if result['won'] else -1.005) if accepted else None)
if __name__ == '__main__':
    print(json.dumps(verify(*[json.loads(Path(f).read_text()) for f in sys.argv[1:]])))
