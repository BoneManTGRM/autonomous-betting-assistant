"""Exercise the Streamlit scan button with synthetic provider data and no network."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import adaptive_learning, live_odds, pick_hold_store
from autonomous_betting_agent.odds_lock_tools import (
    lock_rows, prepare_lock_candidates, profit_units, recommended_stake_units,
)
from autonomous_betting_agent.prediction_stage_evidence import SESSION_KEY, capture_stage_evidence
from autonomous_betting_agent.profit_guard import add_profit_guard, filter_profit_guard

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def scan(monkeypatch, tmp_path):
    from autonomous_betting_agent import forward_ledger
    monkeypatch.setattr(forward_ledger, 'default_path', lambda: tmp_path / 'journal.db')
    def deny(*args, **kwargs):
        raise AssertionError('No external calls allowed')

    monkeypatch.setattr(socket.socket, 'connect', deny)
    for key in ('SPORTSDATAIO_API_KEY', 'WEATHERAPI_KEY', 'WEATHER_API_KEY', 'BALLDONTLIE_API_KEY',
                'BDL_API_KEY', 'BALLDONTLIE_KEY', 'NEWSAPI_KEY', 'PERPLEXITY_API_KEY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('ODDS_API_KEY', 'synthetic')
    monkeypatch.setattr(adaptive_learning, 'load_pattern_index', lambda *a: {})
    monkeypatch.setattr(adaptive_learning, 'learning_drift_summary', lambda *a: {})
    saves = []
    monkeypatch.setattr(pick_hold_store, 'save_held_rows',
                        lambda key, frame, workspace: saves.append((key, frame.copy(), workspace)))
    sport = live_odds.SportInfo('synthetic', '', 'Synthetic', '', True, False)
    monkeypatch.setattr(live_odds, 'list_sports', lambda *a, **kw: [sport])
    event = live_odds.summarize_event({
        'sport_key': sport.key, 'sport_title': sport.title, 'id': 'new-event',
        'commence_time': (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
        'home_team': 'A', 'away_team': 'B',
        'bookmakers': [{'title': f'Synthetic book {i}', 'markets': [{'key': 'h2h', 'outcomes': [
            {'name': 'A', 'price': 1.8 if i == 0 else 1.4}, {'name': 'B', 'price': 3.1}
        ]}]} for i in range(8)],
    })
    events = [event]
    monkeypatch.setattr(live_odds, 'scan_market', lambda *a, **kw: events)
    return events, saves


def predictor(route):
    app = AppTest.from_file(str(ROOT / 'streamlit_app.py')).run(timeout=30)
    app.session_state['aba_test_window_id'] = 'other_window'
    app.session_state['pro_predictor_all_rows'] = [{'event_id': 'previous'}]
    app.session_state[SESSION_KEY] = capture_stage_evidence([{'event_id': 'previous'}], origin_route=route)
    app.switch_page(f'pages/{route}.py').run(timeout=30)
    assert not app.exception
    return app


def run_scan(app):
    next(x for x in app.button if x.label == 'Run Pro Predictor').click().run(timeout=30)
    assert not app.exception


@pytest.mark.parametrize('route', ['pro_predictor', 'pro_predictor_volume'])
def test_real_context_builder_and_local_ranker_without_provider_calls(scan, route):
    events, saves = scan
    ranker = adaptive_learning.apply_adaptive_learning
    widget = st.number_input
    app = predictor(route)
    run_scan(app)
    assert adaptive_learning.apply_adaptive_learning is ranker
    assert st.number_input is widget
    assert app.session_state['pro_predictor_latest_workspace_id'] == 'other_window'
    assert len(saves) == 3 and all(workspace == 'other_window' for _, _, workspace in saves)
    rows = app.session_state['pro_predictor_latest_rows']
    assert rows and rows[0]['model_market_edge'] > 0
    assert rows[0]['best_price'] == 1.8 and rows[0]['bookmaker'] == 'Synthetic book 0'
    assert rows[0]['average_price'] == pytest.approx(1.45)
    assert all(row['test_window_id'] == 'other_window' and row['event_id'] == 'new-event' for row in rows)
    for row in rows:
        assert row['sports_analysis_supported'] is False and row['odds_verified'] is False
        assert row['agent_decision'] in {'watch_only', 'research_watch'}
        assert row['suggested_stake_units'] == row['recommended_stake_units'] == 0
        assert not row['lock_ready']
    assert json.loads(app.session_state[SESSION_KEY])['row_count'] == 2
    assert any('aba_scan_journal' in b.proto.id for b in app.get('download_button'))
    assert all('_capture_index' not in row for row in rows)
    if route.endswith('volume'):
        assert 'pattern_points' in rows[0] and not rows[0]['profit_official_ok']
        assert app.session_state['predictor_dashboard_sync_report']['status'] == 'research_only'
    else:
        assert 'pattern_points' not in rows[0]
    assert lock_rows(rows, include_watch=True, strict=True).empty

    events.clear()
    app.session_state['market_optimizer_source_key'] = 'pro_predictor_latest_rows'
    app.session_state['market_optimizer_draft'] = {'event_id': 'new-event'}
    run_scan(app)
    app.run(timeout=30)
    for key in (SESSION_KEY, 'pro_predictor_all_rows', 'pro_predictor_latest_rows',
                'pro_predictor_latest_workspace_id', 'market_optimizer_draft'):
        assert key not in app.session_state
    assert len(saves) == 3


@pytest.mark.parametrize('route', ['pro_predictor', 'pro_predictor_volume'])
def test_no_pass_keeps_only_this_runs_pre_ranking_evidence(scan, route):
    _, saves = scan
    app = predictor(route)
    next(x for x in app.number_input if x.label == 'Minimum model probability').set_value(.99)
    run_scan(app)
    assert not saves
    assert any('aba_scan_journal' in b.proto.id for b in app.get('download_button'))
    assert 'pro_predictor_all_rows' not in app.session_state
    assert json.loads(app.session_state[SESSION_KEY])['rows'][0]['fields']['provider_event_id'] == 'new-event'
    assert any('aba_stage_evidence_download' in b.proto.id for b in app.get('download_button'))
    app.run(timeout=30)
    assert not any('aba_prediction_capture_download' in b.proto.id for b in app.get('download_button'))


@pytest.mark.parametrize('field,value', [('sports_analysis_supported', False),
                                        ('sports_analysis_supported', 'False'),
                                        ('model_probability_source', 'market_baseline_only')])
def test_research_cannot_turn_into_value_or_an_official_stake(field, value):
    row = {'event': 'A vs B', 'prediction': 'A', 'bookmaker': 'Synthetic', 'decimal_price': 2.,
           'model_probability': .7, 'agent_decision': 'play_strong', 'lock_ready': True,
           'event_start_utc': '2099-01-01T00:00:00Z', field: value}
    guarded = add_profit_guard(pd.DataFrame([row]))
    assert guarded.iloc[0]['final_recommendation_gate'] == 'WATCHLIST'
    assert guarded.iloc[0]['suggested_stake_units'] == 0
    assert len(filter_profit_guard(guarded, 'Volume')) == 1
    assert filter_profit_guard(guarded, 'Official').empty
    assert prepare_lock_candidates([row]).empty
    assert lock_rows([row], include_watch=True, strict=True).empty
    research = lock_rows([row], include_watch=True).iloc[0]
    assert not research['official_lock_ready']
    assert research['agent_decision'] == 'watch_only'
    assert research['stake_units'] == research['kelly_fraction'] == 0
    for result in ('win', 'loss'):
        assert profit_units({**research.to_dict(), 'result_status': result}) == 0


def test_price_only_watchlist_and_invalid_values_have_no_stake():
    for probability in (.49, .5, .7):
        assert recommended_stake_units({'agent_decision': 'watch_only',
                                        'decimal_price': 2.0, 'model_probability': probability}) == 0
    observed = add_profit_guard(pd.DataFrame([{'model_probability': .6, 'decimal_price': 1.65},
                                            {'model_probability': .7, 'decimal_price': float('inf')},
                                            {'model_probability': .7, 'decimal_price': 2.0}]))
    assert observed['suggested_stake_units'].tolist()[:2] == [0.0, 0.0]
    assert observed.iloc[2]['suggested_stake_units'] > 0


@pytest.mark.parametrize('language', ['en', 'es'])
def test_review_preserves_duplicates_and_refuses_wrong_workspace_or_changed_bytes(scan, language):
    app = AppTest.from_file(str(ROOT / 'streamlit_app.py')).run(timeout=30)
    stage = capture_stage_evidence([{'event_id': 'same'}, {'event_id': 'same'}, {}],
                                   origin_route='pro_predictor_volume')
    app.session_state[SESSION_KEY] = stage
    app.switch_page('pages/forward_test_tracker.py').run(timeout=30)
    if language == 'es':
        app.radio(key='aba_radio_forward_test_language').set_value('Español').run(timeout=30)
    assert not app.exception
    assert [m.value for m in app.metric] == ['3', '1', '1']
    assert app.text_area(key='aba_prospective_v1_source').value == ''
    assert any('aba_stage_evidence_download' in b.proto.id for b in app.get('download_button'))
    app.session_state[SESSION_KEY] = stage.replace('same', 'edited')
    app.run(timeout=30)
    assert not app.exception and not app.metric
    assert not any('aba_stage_evidence_download' in b.proto.id for b in app.get('download_button'))
    app.session_state[SESSION_KEY] = stage
    app.session_state['aba_test_window_id'] = 'other_window'
    app.run(timeout=30)
    assert not app.exception and not app.metric
    assert not any('aba_stage_evidence_download' in b.proto.id for b in app.get('download_button'))


@pytest.mark.parametrize('price', [1.5, 2.0, float('inf'), float('nan')])
def test_claimed_positive_ev_never_overrides_actual_unusable_or_nonpositive_quote(price):
    row = {'event': 'A vs B', 'prediction': 'A', 'bookmaker': 'Synthetic',
           'model_probability': .5, 'decimal_price': price, 'model_edge': .1,
           'expected_value_per_unit': .2, '_robust_expected_value': .2,
           'agent_decision': 'play_small', 'event_start_utc': '2099-01-01T00:00:00Z'}
    assert recommended_stake_units(row) == 0
    assert lock_rows([row], strict=True, require_future=True).empty


@pytest.mark.parametrize('evidence', [{'odds_verified': False}, {'bookmaker': 'consensus_average'},
                                       {'price_timestamp': 'broken'}, {'price_timestamp': '2099-01-01T00:00:00Z'},
                                       {'price_timestamp': '1999-01-01T00:00:00Z'}])
def test_explicit_quote_failures_do_not_earn_stakes_or_official_locks(evidence):
    row = {'event': 'A vs B', 'prediction': 'A', 'bookmaker': 'Synthetic',
           'model_probability': .7, 'decimal_price': 2.0, 'agent_decision': 'play_small',
           'event_start_utc': '2099-01-01T00:00:00Z', **evidence}
    assert recommended_stake_units(row) == 0
    assert lock_rows([row], strict=True, require_future=True).empty
    assert add_profit_guard(pd.DataFrame([row])).iloc[0]['suggested_stake_units'] == 0


@pytest.mark.parametrize("route", ["pro_predictor", "pro_predictor_volume"])
def test_mlb_ticket_board_after_real_scan(scan, route):
    from dataclasses import replace
    from copy import deepcopy
    events, saves = scan
    events[:] = [replace(events[0], sport_key="baseball_mlb", sport_title="MLB", event_id=str(i),
                         home_team="Home " + str(i), away_team="Away " + str(i)) for i in range(4)]
    app = predictor(route)
    run_scan(app)
    original = deepcopy(app.session_state["pro_predictor_latest_rows"])
    assert len(original) >= 4
    for size, count in [(2, 6), (3, 4), (4, 1)]:
        app.selectbox(key="pp_size").select(size).run(timeout=30)
        assert not app.exception
        board = next(w for w in app.selectbox if w.label == "Ranked MLB tickets")
        assert len(board.options) == count
        assert app.session_state["pro_predictor_latest_rows"] == original
        assert len(saves) == 3
    events.clear()
    run_scan(app)
    app.run(timeout=30)
    assert not any(w.label == "Ranked MLB tickets" for w in app.selectbox)
