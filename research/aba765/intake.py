"""Research receipt journal. No wagering. Externally provisioned trusted keys required."""
from cohort import authenticate, collect, check, utc, digest, verify, datetime, timezone, timedelta, json

def capture(db, lock, trust, stage, clock=lambda: datetime.now(timezone.utc), **kwargs):
    s = authenticate(lock, trust, 'lock')
    check(stage in ['issue', 'delay'] and s['minutes'] == 35 and (len(s['legs']) in [2, 3]))
    check(len({l['start'] for l in s['legs']}) == 1)
    check(utc(s['locked']) <= utc(s['legs'][0]['start']) - timedelta(minutes=35))
    db.execute('CREATE TABLE IF NOT EXISTS events(id TEXT,stage TEXT,body TEXT,hash TEXT,PRIMARY KEY(id,stage))')
    pk = s['ticket_id']
    prev = ''
    if stage == 'delay':
        body, prev = db.execute("SELECT body,hash FROM events WHERE id=? AND stage='issue'", (pk,)).fetchone()
        earlier = json.loads(body)
        check(digest(earlier) == prev and earlier['lock'] == lock and (earlier['keys'] == digest(trust)) and earlier['ok'])
    record = dict(lock=lock, stage=stage, keys=digest(trust), previous=prev, ok=False, at=clock().isoformat())
    try:
        record['pair'] = collect(s, trust, stage, clock, **kwargs)
        record['ok'] = True
    except Exception as exc:
        record['failure'] = type(exc).__name__
    with db:
        db.execute('INSERT INTO events VALUES(?,?,?,?)', (pk, stage, json.dumps(record), digest(record)))
    return record

def reconcile(db, ticket, result, trust):
    prev = ''
    bundle = []
    for stage in ('issue', 'delay'):
        body, h = db.execute('SELECT body,hash FROM events WHERE id=? AND stage=?', (ticket, stage)).fetchone()
        d = json.loads(body)
        check(digest(d) == h and d['previous'] == prev and (d['stage'] == stage) and d['ok'] and (d['keys'] == digest(trust)))
        if stage == 'issue':
            bundle.append(d['lock'])
        check(d['lock'] == bundle[0] and d['lock']['record']['ticket_id'] == ticket)
        bundle += d['pair']
        prev = h
    return verify(bundle + [result], trust, lengths=(2, 3))
