from evidence import *
from copy import deepcopy
import pytest, pandas as pd, numpy as np

def demo():
    s = dict(ticket_id='demo', book='fixture', currency='USD', stake=1, rules='R', model='model', legs=[dict(game=i, teams=[2 * i, 2 * i + 1], market='run line', side='home', line=0.5, selection_id=str(i), start='2027-04-01T18:00:00Z') for i in [1, 2]], direct=0.85, offset=0.86, lower=0.82, locked='2027-04-01T17:29:00Z', lock_id='lock')
    qs = []
    for at in ['2027-04-01T17:30:00Z', '2027-04-01T17:35:00Z']:
        for p in ['A', 'B']:
            qs.append(dict(provider=p, at=at, observed=at, kind='book_combined_quote', active=True, decimal=1.55, ticket=deepcopy({k: s[k] for k in ('ticket_id', 'book', 'rules', 'legs', 'currency', 'stake')}), receipt_id=at + p))
    return (s, qs, dict(A='one', B='two'), dict(lock=deepcopy(s), **{q['receipt_id']: deepcopy(q) for q in qs}))
from signed import *
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature

def fixture(mode):
    s, q, o, _ = demo()
    s.update(schedule='demo', minutes=35, locked='2027-04-01T17:23:00Z', type='R', negative=0.84, positive=0.84, shock=0.82, weakest=0.88)
    for item in q:
        item['observed'] = item['at'] = (utc(item['at']) - timedelta(minutes=5)).isoformat()
    result = dict(settled=True, won=True, time='2027-04-02T00:00:00Z', price=1.55, ticket=deepcopy(q[0]['ticket']))
    if mode == 'stale':
        q[0]['observed'] = '2027-04-01T17:24:54Z'
    if mode == 'product':
        q[0]['kind'] = 'product'
    if mode == 'line':
        q[1]['ticket']['legs'][0]['line'] = 3.5
    if mode == 'delay':
        q[3]['at'] = '2027-04-01T17:30:01Z'
    if mode == 'origin':
        o['B'] = o['A']
    if mode == 'price':
        result['price'] = 1.56
    if mode == 'settle':
        result['settled'] = False
    if mode == 'risk':
        s['negative'] = 0.79
    roles = {'A': 'quote', 'B': 'quote', 'S': 'lock', 'R': 'result'}
    keys = {k: Ed25519PrivateKey.generate() for k in roles}
    if mode == 'clone':
        keys['B'] = keys['A']
    trust = {k: dict(role=v, origin=o.get(k), public=keys[k].public_key().public_bytes_raw().hex()) for k, v in roles.items()}
    for k, source in [('A', 'book'), ('B', 'mirror')]:
        trust[k].update(source=source, url='https://' + k + '.invalid/quotes')
    plan = dict(version='761-replace35', slots=[s['legs'][0]['start']], schedule=s['schedule'], model=s['model'], keys=digest(trust), frozen='2027-01-01T00:00:00Z')
    s['plan'] = digest(plan)
    bundle = []
    for who, r in [('S', s), ('R', result)] + [(j['provider'], j) for j in q]:
        bundle.append(dict(issuer=who, record=r, signature=keys[who].sign(encode([who, roles[who], r])).hex()))
    if mode == 'edit':
        s['stake'] = 2
    return (bundle, trust)

@pytest.mark.parametrize('mode', ['ok', 'stale', 'product', 'line', 'delay', 'origin', 'price', 'settle', 'risk', 'clone', 'edit'])
def test_payload(mode):
    a = fixture(mode)
    if mode == 'ok':
        assert verify(*a)['net'] == pytest.approx(0.435)
    elif mode == 'risk':
        assert not verify(*a)['eligible']
    else:
        with pytest.raises((ValueError, InvalidSignature)):
            verify(*a)
from cohort import audit, collect, digest

def test_cohort():
    b, t = fixture('ok')
    s = b[0]['record']
    slot = s['legs'][0]['start']
    p = dict(version='761-replace35', slots=[slot], schedule='demo', model='model', keys=digest(t), frozen='2027-01-01T00:00:00Z')
    assert audit(p, digest(p), {slot: b}, t)['graded'] == 1
    with pytest.raises(ValueError):
        audit(p, digest(p), {}, t)
    with pytest.raises(ValueError):
        audit(p, 'changed', {slot: b}, t)

@pytest.mark.parametrize('stage,offset', [('issue', 2), ('delay', 4)])
def test_capture(stage, offset):
    b, t = fixture('ok')
    s = b[0]['record']

    class Response:
        status_code = 200

        def __init__(self, url, **kw):
            self.data = b[offset + int('B.invalid' in url)]

        def json(self):
            return self.data
    now = utc(b[offset]['record']['at'])
    assert collect(s, t, stage, lambda: now, Response) == b[offset:offset + 2]
    with pytest.raises(ValueError):
        collect(s, t, stage, lambda: now + timedelta(seconds=6), Response)
from blind764 import *

def signed_pass_study():
    _, trust = fixture('ok')
    key = Ed25519PrivateKey.generate()
    trust['S']['public'] = key.public_key().public_bytes_raw().hex()
    slot = '2027-04-01T18:00:00Z'
    p = dict(version='764', league='MLB', code=freeze(), models={k: 'model-' + k for k in ROSTER}, slots=[slot], games={slot: [1, 2]}, schedule='example', keys=digest(trust), frozen='2027-01-01T00:00:00Z')
    records = {}
    for k, v in p['models'].items():
        r = dict(action='pass', reason='uncertain', slot=slot, plan=digest(dict(p, model=v)), at='2027-04-01T17:24:00Z')
        records[k] = {slot: dict(issuer='S', record=r, signature=key.sign(encode(['S', 'lock', r])).hex())}
    return p, records, trust


def test_blind():
    p, records, trust = signed_pass_study()
    assert all((x['roi'] is None for x in evaluate(p, digest(p), records, trust).values()))
    with pytest.raises(ValueError):
        evaluate(p, 'changed', records, trust)
    records.pop('repair')
    with pytest.raises(ValueError):
        evaluate(p, digest(p), records, trust)

from replay import unpack, INPUTS
from review import report, paired
from zipfile import ZipFile
import importlib.util


def test_archive(tmp_path):
    f = tmp_path / "data.zip"
    with ZipFile(f, "w") as z:
        for item in INPUTS:
            z.writestr(item, "fixture")
        z.writestr("../outside", "no")
        z.writestr("script.py", "no")
    out = tmp_path / "run"
    unpack(f, out)
    assert {p.name for p in out.iterdir()} == set(INPUTS)
    assert not (tmp_path / "outside").exists()
    with pytest.raises(FileExistsError):
        unpack(f, out)


def test_old_aba_guard(tmp_path):
    file = tmp_path / "results764.csv"
    file.write_text("model,start,date,net,won\n762,A,2026-01-01,0.3,1.0\nstrict,A,,,\n")
    result = report(tmp_path)
    assert result["models"]["strict"]["roi"] is None
    assert result["verified_roi"] is None and result["status"] == "HOLD"
    path = Path(__file__).resolve().parents[2] / "autonomous_betting_agent" / "odds_api.py"
    spec = importlib.util.spec_from_file_location("original_aba", path)
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    assert api.is_research_projection(result)
    assert api.odds_api_payload_to_rows([result]) == []
    with file.open("a") as handle:
        handle.write("762,A,2026-01-01,0.3,1.0\n")
    with pytest.raises(ValueError):
        report(tmp_path)


def test_dates():
    base = {"A": (1, -1), "B": (2, .1), "C": (2, .2)}
    other = {"A": (1, .2), "B": (2, -.1), "D": (3, 5)}
    z = paired(base, other)
    assert z["reference"]["graded"] == 2
    assert z["worst_drop_one_date"] == pytest.approx(-.2)
    assert z == paired(base, other)


def test_signed_study_in_streamlit(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    root = Path(__file__).resolve().parents[2]
    if not (root / "pages/ticket_lab.py").is_file():
        pytest.skip("Standalone research package")
    plan, records, trust = signed_pass_study()
    for name, data in (("plan", plan), ("records", records), ("trust", trust)):
        (tmp_path / (name + ".json")).write_text(json.dumps(data))
    pin = tmp_path / "pin.txt"
    pin.write_text(digest(plan))
    monkeypatch.setenv("ABA_PRIVATE_STUDY_DIR", str(tmp_path))
    monkeypatch.delenv("ABA_PRIVATE_REPLAY_ARCHIVE", raising=False)
    app = AppTest.from_file(str(root / "streamlit_app.py"), default_timeout=60)
    app.run().switch_page("pages/ticket_lab.py").run()

    def check():
        next(b for b in app.button if b.label == "Check study").click().run()
        assert not app.exception

    check()
    assert not app.error
    assert any(set(d.value.index) == set(ROSTER) and d.value.roi.isna().all()
               for d in app.dataframe)
    pin.write_text("changed")
    check()
    assert app.error and not any(set(d.value.index) == set(ROSTER) for d in app.dataframe)
