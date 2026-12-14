"""Offline regressions for scan handoffs, proof identity and ledger persistence."""
from pathlib import Path

import pandas as pd
import pytest
import requests
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import commercial_platform_tools as ledger
from autonomous_betting_agent import pick_hold_store as held
from autonomous_betting_agent.dashboard_ledger_bridge import choose_dashboard_rows
from autonomous_betting_agent.ledger_types import public_metric_allowed
from autonomous_betting_agent.odds_lock_tools import lock_rows, proof_hash
from autonomous_betting_agent.row_normalizer import normalize_frame

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    def no_external_calls(*args, **kwargs):
        pytest.fail("An offline ledger operation contacted an external service")

    monkeypatch.setattr(requests.sessions.Session, 'request', no_external_calls)
    monkeypatch.setattr(held, '_github_token', lambda: '')
    monkeypatch.setattr(held, 'DATA_DIR', tmp_path / 'held')
    store = {}
    monkeypatch.setattr(held, '_memory_store', lambda: store)
    monkeypatch.setattr(ledger, 'DEFAULT_LEDGER_PATH', tmp_path / 'ledger.csv')
    monkeypatch.chdir(tmp_path)


def lock(key='first', **updates):
    row = dict(event='Alpha at Beta', event_id='fixture', prediction='Beta', sport='soccer',
               market_type='h2h', model_probability=0.66, decimal_price=2.0, bookmaker='Test Book',
               proof_id=key, locked_at_utc='2026-04-01T01:00:00Z', event_start_utc='2026-04-01T02:00:00Z',
               stake_units=0.5, result_status='pending')
    row.update(updates)
    row['proof_hash'] = proof_hash(row)
    return row


@pytest.mark.parametrize('status', ['win', 'pending', 'loss'])
def test_raw_rows_cannot_create_proof_during_import_or_startup(status):
    # The old i18n hook replaced the ledger filter during page import.
    from autonomous_betting_agent import advisory_i18n_phase3e5, proof_upload_source_patch
    proof_upload_source_patch.install()
    row = dict(event='Alpha at Beta', prediction='Beta', lock_ready=True,
               event_start_utc='2026-04-01T02:00:00Z', odds_timestamp='2026-04-01T01:00:00Z',
               verified_grade=status, proof_status='locked_before_start')
    normalized = normalize_frame(pd.DataFrame([row]))
    assert not {'proof_id', 'proof_hash', 'locked_at_utc'}.intersection(normalized.columns)
    assert ledger.filter_locked_proof_rows(normalized).empty
    assert ledger.proof_audit_summary(normalized)['proof_quality_score'] == 0
    assert not public_metric_allowed(row)


def test_audit_requires_actual_time_and_original_hash():
    missing_hash = lock()
    missing_hash.pop('proof_hash')
    late = lock('late', locked_at_utc='2026-04-01T03:00:00Z', proof_status='locked_before_start')
    legacy = lock('OLP-SYN-0123', proof_source_type='lock_ready_verified_tracker')
    research = lock('research', ledger_type='research_test_future_only', public_confidence='Research/Test')
    assert not public_metric_allowed(legacy)
    assert not public_metric_allowed(research)
    audit = ledger.proof_audit_frame([missing_hash, late, legacy]).set_index('proof_id')
    assert audit.loc['first', 'hash_status'] == 'hash_mismatch'
    assert audit.loc['late', 'lock_status'] == 'invalid_after_start'
    assert audit.loc['OLP-SYN-0123', 'lock_status'] == 'reconstructed'
    assert set(audit.audit_status) == {'review'}


def test_default_path_persists_real_lock_without_cache_or_other_workspace(tmp_path, monkeypatch):
    original = lock(event_start_utc='2099-01-01T00:00:00Z', agent_decision='play_small')
    for field in ('proof_id', 'proof_hash', 'locked_at_utc'):
        del original[field]
    locked = lock_rows([original], strict=True, require_future=True)
    ledger.save_persistent_ledger(locked, workspace_id='alpha')
    monkeypatch.setattr(ledger, 'load_held_rows', lambda *a: [])
    assert (tmp_path / 'ledger_alpha.csv').is_file()
    assert ledger.load_persistent_ledger(workspace_id='beta').empty
    actual = ledger.load_persistent_ledger(workspace_id='alpha')
    assert actual.proof_id.tolist() == locked.proof_id.tolist()
    assert ledger.proof_audit_frame(actual).iloc[0].audit_status == 'pass'


def test_later_pending_upload_appends_without_erasing_results_or_rematches():
    workspace = 'season'
    ledger.save_persistent_ledger([lock(result_status='win')], workspace_id=workspace)
    stale = lock(official_lock_ready=True, source_file='import.csv')
    rematch = lock('rematch', event_id='new-event', event_start_utc='2026-05-02T02:00:00Z',
                   source_file='import.csv')
    ledger.save_persistent_ledger([stale, rematch], workspace_id=workspace)
    ledger.save_persistent_ledger([lock('third', event_id='third')], workspace_id=workspace)
    actual = ledger.load_persistent_ledger(workspace_id=workspace).set_index('proof_id')
    assert actual.result_status.to_dict() == {'first': 'win', 'rematch': 'pending', 'third': 'pending'}


def test_explicit_files_are_independent_and_do_not_publish_held_data(tmp_path):
    for name in ('one', 'two'):
        target = tmp_path / f'{name}.csv'
        ledger.save_persistent_ledger([lock(name)], path=target)
        assert ledger.load_persistent_ledger(path=target).proof_id.tolist() == [name]
    assert ledger.load_persistent_ledger().empty
    assert not held.DATA_DIR.exists()


@pytest.mark.parametrize('old', [
    'unexpected,legacy\nA,keep\n', 'proof_id,locked_at_utc\nP,"bad\n',
    'proof_id,locked_at_utc,test_window_id\nP,t,other\n',
    'proof_id,locked_at_utc\nP,t\nP,t2\n', 'proof_id,locked_at_utc\nP,t\nQ,\n',
])
def test_save_preserves_unrecognized_mixed_or_ambiguous_files(old):
    target = ledger.persistent_ledger_path('alpha')
    target.write_text(old)
    with pytest.raises(ValueError):
        ledger.save_persistent_ledger([lock()], workspace_id='alpha')
    assert target.read_text() == old
    assert not held.DATA_DIR.exists()


def test_workspace_tags_checked_before_session_lookup_or_relabeling():
    state = {'aba_test_window_id': 'alpha', ledger.LOCKED_STORE_KEY: [lock(test_window_id='alpha')],
             'pro_predictor_latest_rows': [lock(workspace_id='alpha')], 'pro_predictor_all_rows': [lock()],
             'aba_pre_ranking_evidence_json': 'alpha', 'ara_latest_predictions': [lock()]}
    assert choose_dashboard_rows('beta', session_state=state)['selected_source'] == 'empty'
    ledger.select_workspace(state, 'beta')
    assert state == {'aba_test_window_id': 'beta'}
    with pytest.raises(ValueError):
        ledger.save_persistent_ledger([lock(test_window_id='alpha', workspace_id='beta')], workspace_id='beta')
    assert not ledger.persistent_ledger_path('beta').exists()


def test_clear_in_custom_workspace_preserves_default_and_backup():
    key = 'pro_predictor_latest_rows'
    for workspace in ('test_01', 'alpha'):
        held.save_held_rows(key, [lock(workspace)], workspace)
    held.clear_held_rows(key, 'alpha')
    held._memory_store().clear()
    assert not held.load_held_rows(key, 'alpha')
    assert held.load_held_rows(key, 'test_01') == [lock('test_01')]


@pytest.mark.parametrize('page', ['odds_lock_pro', 'report_studio'])
def test_core_pages_ignore_another_clients_rows(page):
    app = AppTest.from_file(str(ROOT / 'streamlit_app.py')).run(timeout=45)
    app.session_state['aba_test_window_id'] = 'beta'
    app.session_state[ledger.LOCKED_STORE_KEY] = [lock(test_window_id='alpha')]
    app.session_state['pro_predictor_latest_rows'] = [lock(workspace_id='alpha')]
    app.switch_page(f'pages/{page}.py').run(timeout=45)
    assert not app.exception
    assert app.warning
    assert not app.main.metric and not app.main.get('download_button')


@pytest.mark.parametrize('data', ['broken', '{"rows":[{}]}', '{"rows":[{"proof_id":"unmerged","locked_at_utc":"t"}]}'])
def test_legacy_held_backup_cannot_be_lost_even_when_cache_is_warm(data):
    ledger.save_persistent_ledger([lock()], workspace_id='alpha')
    backup = held._backup_path_for(ledger.LOCKED_STORE_KEY, 'alpha')
    backup.write_text(data)
    original = ledger.persistent_ledger_path('alpha').read_bytes()
    with pytest.raises(ValueError):
        ledger.save_persistent_ledger([lock('second')], workspace_id='alpha')
    assert backup.read_text() == data
    assert ledger.persistent_ledger_path('alpha').read_bytes() == original


def test_legacy_upload_rejects_foreign_workspace_and_recovers_only_as_research():
    app = AppTest.from_file(str(ROOT / 'streamlit_app.py')).run(timeout=45)
    app.session_state['aba_test_window_id'] = 'alpha'
    app.switch_page('pages/save_locked_upload.py').run(timeout=45)
    wrong = pd.DataFrame([lock(workspace_id='beta')]).to_csv(index=False).encode()
    app.file_uploader[0].set_value(('other.csv', wrong, 'text/csv')).run(timeout=45)
    assert not app.exception
    assert app.error and not app.main.button
    assert not ledger.persistent_ledger_path('alpha').exists()
    legacy = dict(event='A vs B', prediction='A', ledger_type='official', result_status='win',
                  prediction_timestamp='2025-01-01T00:00:00Z', event_start_utc='2025-01-01T02:00:00Z')
    data = pd.DataFrame([legacy]).to_csv(index=False).encode()
    app.file_uploader[0].set_value(('old.csv', data, 'text/csv')).run(timeout=45)
    assert not app.exception and app.warning
    app.main.button[0].click().run(timeout=45)
    assert not app.exception and app.success
    saved = ledger.load_persistent_ledger(workspace_id='alpha')
    recovered = saved.iloc[0].to_dict()
    assert recovered['locked_at_utc'] == recovered['imported_at_utc'] != legacy['prediction_timestamp']
    assert recovered['proof_status'] == 'reconstructed'
    assert not public_metric_allowed(recovered)
    assert ledger.proof_audit_frame(saved).iloc[0].audit_status == 'review'
    assert not public_metric_allowed(lock(ledger_type='all_high_confidence_internal_test'))
