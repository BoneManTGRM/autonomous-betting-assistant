"""Frozen paper study. Requires EXTERNAL pins for plan digest and trusted keys."""
from signed import encode, verify, check, utc, timedelta, Ed25519PublicKey
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
import hashlib, json, requests, sys
from datetime import datetime, timezone
from pathlib import Path

def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()

def authenticate(e, trust, role):
    who = e['issuer']
    m = trust[who]
    r = e['record']
    check(m['role'] == role)
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(m['public'])).verify(bytes.fromhex(e['signature']), encode([who, role, r]))
    return r

def collect(s, trust, stage, clock=lambda: datetime.now(timezone.utc), get=requests.get):
    check(stage in ('issue', 'delay'))
    t = utc(s['legs'][0]['start']) - timedelta(minutes=35 if stage == 'issue' else 30)
    check(0 <= (clock() - t).total_seconds() <= 5)
    feeds = {i: m for i, m in trust.items() if m['role'] == 'quote'}
    check(len(feeds) == 2 and {m['source'] for m in feeds.values()} == {'book', 'mirror'})
    check(len(set((m['origin'] for m in feeds.values()))) == 2)
    check(len(set((urlsplit(m['url']).hostname for m in feeds.values()))) == 2)

    def one(i):
        url = feeds[i]['url']
        u = urlsplit(url)
        check(u.scheme == 'https' and u.hostname and (not u.username) and (not u.query) and (not u.fragment))
        res = get(url, params={'ticket_id': s['ticket_id'], 'time': t.isoformat()}, allow_redirects=False, timeout=4)
        check(res.status_code == 200)
        e = res.json()
        check(e['issuer'] == i)
        q = authenticate(e, trust, 'quote')
        check(q['provider'] == i and utc(q['at']) == t and (0 <= (t - utc(q['observed'])).total_seconds() <= 5))
        check(q['ticket'] == {k: s[k] for k in ('ticket_id', 'book', 'currency', 'rules', 'legs', 'stake')})
        check(q['active'] is True and q['kind'] == 'book_combined_quote' and (q['decimal'] > 1))
        return e
    with ThreadPoolExecutor(2) as pool:
        pair = list(pool.map(one, feeds))
    check(pair[0]['record']['decimal'] == pair[1]['record']['decimal'] and 0 <= (clock() - t).total_seconds() <= 5)
    return pair

def audit(plan, pin, records, trust):
    check(digest(plan) == pin and plan['keys'] == digest(trust) and (plan['version'] in ('761-replace35', '762', '764')))
    slots = plan['slots']
    check(slots and set(slots) == set(records) and (len(slots) == len(set(map(utc, slots)))))
    check(utc(plan['frozen']) < min(map(utc, slots)) - timedelta(minutes=35))
    check(plan['schedule'] and plan['model'])
    seen = set()
    games = set()
    nets = []
    passes = 0
    rejects = 0
    for slot in sorted(slots):
        b = records[slot]
        t = utc(slot) - timedelta(minutes=35)
        if isinstance(b, dict):
            r = authenticate(b, trust, 'lock')
            check(r['action'] in ['pass', 'unavailable'] and r['reason'] and (r['slot'] == slot) and (r['plan'] == pin))
            check(utc(plan['frozen']) <= utc(r['at']) <= t + timedelta(seconds=305 if r['action'] == 'unavailable' else 0))
            passes += int(r['action'] == 'pass')
            rejects += int(r['action'] == 'unavailable')
            continue
        out = verify(b, trust)
        s, = [e['record'] for e in b if trust[e['issuer']]['role'] == 'lock']
        check(s['model'] == plan['model'] and s['schedule'] == plan['schedule'] and (s['plan'] == pin))
        check(s['legs'][0]['start'] == slot and utc(plan['frozen']) <= utc(s['locked']) <= t)
        check({trust[e['issuer']]['source'] for e in b if trust[e['issuer']]['role'] == 'quote'} == {'book', 'mirror'})
        ids = [s['lock_id'], s['ticket_id']] + [e['record']['receipt_id'] for e in b if trust[e['issuer']]['role'] == 'quote']
        check(len(set(ids)) == len(ids) and (not seen.intersection(ids)))
        seen.update(ids)
        check(not games.intersection((l['game'] for l in s['legs'])))
        games.update((l['game'] for l in s['legs']))
        if out['eligible']:
            nets.append(out['net'])
        else:
            rejects += 1
    n = len(nets)
    return dict(slots=len(slots), passes=passes, rejected=rejects, graded=n, win_rate=sum((x > 0 for x in nets)) / n if n else None, roi=sum(nets) / n if n else None, status='external provenance review required')
if __name__ == '__main__':
    plan, pin, records, trust = sys.argv[1:]
    read = lambda p: json.loads(Path(p).read_text())
    print(json.dumps(audit(read(plan), pin, read(records), read(trust))))
