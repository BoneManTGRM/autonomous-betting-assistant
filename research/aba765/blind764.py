"""Evaluate only complete, externally pinned future cohorts. No automatic registration."""
from cohort import audit, digest, utc, check, authenticate
import json, sys
from pathlib import Path
ROSTER = ['762', 'baseball', 'market', 'hybrid', 'repair', 'strict']

def freeze():
    files = ['cards764.py', 'pitch.cpp', 'fair764.py', 'compete.py', 'challenge.py', 'blind764.py', 'signed.py', 'cohort.py', 'intake.py', 'review.py', 'replay.py', 'evidence.py', 'replication764.py']
    return {name: digest(Path(__file__).with_name(name).read_text()) for name in files}

def evaluate(plan, pin, records, trust):
    check(digest(plan) == pin and plan['version'] == '764' and (plan['code'] == freeze()))
    check(plan['league'] == 'MLB' and set(records) == set(ROSTER) and (set(plan['models']) == set(ROSTER)))
    check(len(set(plan['models'].values())) == len(ROSTER))
    check(utc(plan['frozen']).year >= 2026 and all((utc(s).year >= 2027 for s in plan['slots'])))
    out = {}
    for name in ROSTER:
        sub = dict(plan, model=plan['models'][name])
        for slot, row in records[name].items():
            if isinstance(row, dict):
                continue
            lock, = [authenticate(e, trust, 'lock') for e in row if trust[e['issuer']]['role'] == 'lock']
            check(lock['policy'] == name and lock['league'] == 'MLB' and lock['input_digest'] and lock['forecast_digest'])
            check(all((leg['game'] in plan['games'][slot] for leg in lock['legs'])))
        q = audit(sub, digest(sub), records[name], trust)
        q['observed_both'] = bool(q['graded'] and q['win_rate'] >= 0.8 and (q['roi'] >= 0.1))
        out[name] = q
    return out
if __name__ == '__main__':
    if len(sys.argv) == 1:
        print(json.dumps(freeze(), indent=2))
    else:
        p, pin, r, k = sys.argv[1:]
        read = lambda f: json.loads(Path(f).read_text())
        print(json.dumps(evaluate(read(p), pin, read(r), read(k)), indent=2))
