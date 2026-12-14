"""Forward lock and reporting invariants on synthetic, offline inputs."""
import csv
from datetime import datetime, timedelta, timezone
from io import StringIO

import pandas as pd
import pytest

from autonomous_betting_agent.local_calibration_review import review_calibration
from autonomous_betting_agent.odds_lock_tools import (
    client_view, lock_rows, prepare_lock_candidates, proof_hash, proof_id_from_hash,
    recommended_stake_units, update_profit_columns,
)


def pick(**changes):
    return dict({
        'event': 'Alpha at Beta', 'sport': 'tennis', 'market_type': 'h2h', 'event_id': 'match',
        'prediction': 'Alpha', 'model_probability': .62, 'decimal_price': 2.0, 'bookmaker': 'Book',
        'agent_decision': 'play_strong', 'event_start_utc': '2099-01-01T00:00:00Z',
        'volume_tier': 'a_strict',
    }, **changes)


def official(row, **kwargs):
    return lock_rows([row], strict=True, require_future=True, include_watch=True, **kwargs)


def test_lock_and_report_reprice_all_display_columns_without_rehashing_history():
    row = pick(model_probability='62%', model_edge=.91, model_market_edge=.91,
               computed_ev_decimal=.9, expected_value_per_unit=.9, _robust_decimal_price=1.8,
               _robust_expected_value=.8, _robust_profit_at_80_percent=.9, _price_range_risk=0)
    locked = official(row).iloc[0].to_dict()
    assert locked['model_probability'] == .62
    assert locked['model_edge'] == locked['model_market_edge'] == .12
    assert locked['expected_value_per_unit'] == locked['computed_ev_decimal'] == .24
    assert locked['_robust_expected_value'] == .116
    assert locked['_robust_profit_at_80_percent'] == .44
    assert locked['_price_range_risk'] == pytest.approx(.2)
    assert 'EV 24.0%' in locked['public_reason']
    assert proof_hash(locked) == locked['proof_hash']
    assert proof_id_from_hash(locked['proof_hash']) == locked['proof_id']
    stale = dict(locked, expected_value_per_unit=.007, model_edge=-.8)
    report = update_profit_columns([stale]).iloc[0].to_dict()
    assert report['model_edge'] == .12 and report['expected_value_per_unit'] == .24
    assert report['proof_id'] == locked['proof_id'] and proof_hash(report) == locked['proof_hash']
    assert row['model_edge'] == .91 and stale['model_edge'] == -.8


def test_positive_ev_above_one_stays_in_decimal_units_across_handoffs():
    row = pick(model_probability=.8, decimal_price=3, expected_value_per_unit=1.4)
    locked = official(row)
    assert locked.iloc[0]['expected_value_per_unit'] == 1.4
    assert update_profit_columns(locked).iloc[0]['expected_value_per_unit'] == 1.4


@pytest.mark.parametrize('changes', [
    {'decision': 'WATCH ONLY'}, {'final_action': 'NO BET'}, {'final_recommendation_gate': 'WATCHLIST'},
    {'watch_only': 'yes'}, {'research_only': True}, {'official_ev_pick': '0.0'},
    {'lock_ready': False}, {'official_lock_ready': 'False'}, {'profit_official_ok': 'no'},
    {'sports_analysis_supported': False}, {'provider_verified': False}, {'market_verified': False},
    {'lock_blockers': 'price_mismatch'}, {'audit_status': 'blocked', 'odds_audit_status': 'pass'},
    {'recommended_stake_units': 0}, {'recommended_stake_units': 'invalid'},
    {'suggested_stake_units': -1}, {'_price_range_risk': .6}, {'_price_range_risk': .36},
    {'_price_range_risk': 0, 'worst_price': 1.5, '_robust_expected_value': .4},
    {'_robust_decimal_price': 'broken'}, {'price_range': float('inf')},
    {'_robust_decimal_price': 1.63, '_robust_expected_value': .4},
    {'verified_price': 1.5}, {'minimum_playable_odds': 2.1},
    {'probability_source': 'no-vig'}, {'raw_model_probability_source': 'implied'}, {'ledger_type': 'research'},
    {'provider_timestamp': '2011-02-03T00:00:00Z'}, {'price_timestamp': '2023-03-10T14:20:00Z'},
    {'model_probability': .5074999}, {'recommended_stake_units': False},
])
def test_denied_or_unsafe_quotes_cannot_earn_a_stake_or_premium_label(changes):
    row = pick(**changes)
    assert recommended_stake_units(row) == 0
    assert official(row).empty
    review = prepare_lock_candidates([row], include_watch=True, require_future=True).iloc[0]
    assert not review['official_lock_ready'] and review['lock_blockers']
    assert review['stake_units'] == 0 and review['public_confidence'] == 'Watch'


@pytest.mark.parametrize('changes', [
    {'verified_grade': 'win'}, {'result_status': 'push'}, {'settled_status': 'loss'},
    {'event_status': 'live'}, {'is_live': True}, {'status': 'final'},
    {'bookmaker': '', 'source_file': 'picks.csv'}, {'event_start_utc': '2099-01-01'},
    {'event_start_utc': '2099-01-01T00:00:00Z', 'commence_time': '2099-01-02T00:00:00Z'},
    {'expires_at_utc': '2020-01-01T00:00:00Z'},
])
def test_future_lock_rejects_incomplete_or_already_settled_evidence(changes):
    assert official(pick(**changes)).empty


def test_preview_and_lock_honor_fractional_caps_and_zero_risk():
    row = pick(recommended_stake_units=.125)
    assert 0 < recommended_stake_units(row) <= .125
    assert recommended_stake_units(row, risk_multiplier=0) == 0
    assert official(row, max_units=0).empty
    preview = prepare_lock_candidates([row], max_units=.08, require_future=True).iloc[0]
    assert preview['stake_units'] == official(row, max_units=.08).iloc[0]['stake_units'] == .08


@pytest.mark.parametrize('manual', [True, False])
def test_declared_receipts_are_rechecked_for_current_time_and_match(manual):
    now = datetime.now(timezone.utc)
    source = (dict(source_mode='manual_verified', verification_method='manual', manual_attestation=True)
              if manual else dict(source_mode='provider', provider='Provider',
                                  provider_event_id='match', provider_verified=True))
    row = pick(**source, price_timestamp=(now - timedelta(minutes=1)).isoformat(), sports_analysis_supported=True)
    assert len(official(row)) == 1
    for changes in ({'price_timestamp': ''}, {'price_timestamp': (now - timedelta(minutes=16)).isoformat()},
                    {'price_timestamp': (now + timedelta(minutes=1)).isoformat()},
                    {'sports_analysis_supported': ''}, {'provider_selection': 'Beta'}, {'selection': 'Beta'},
                    {'expires_at_utc': (now - timedelta(minutes=1)).isoformat()}):
        assert official({**row, **changes}).empty


def test_mixed_handoffs_do_not_confuse_missing_pandas_cells_with_denials():
    rows = pd.DataFrame([pick(decision=pd.NA, odds_verified=pd.NA, odds_timestamp=pd.NA),
                         pick(event='Gamma vs Delta', event_id='other', official_lock_ready=False,
                              odds_timestamp='stale')])
    result = lock_rows(rows, strict=True, require_future=True, include_watch=True)
    assert result['event'].tolist() == ['Alpha at Beta']


def test_strict_threshold_accepts_equality_before_rounding_for_display():
    assert len(official(pick(model_probability=.5075))) == 1


def test_private_csv_round_trip_keeps_proof_and_review_evidence_out_of_public_view():
    row = pick(ledger_type='official', sports_analysis_supported=True, model_probability_source='sports_model',
               research_only=False, watch_only=False, is_demo=False, fallback_used=False,
               source_mode='provider', provider_verified=True, provider_event_id='match', provider='Provider',
               price_timestamp=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
    saved = official(row).iloc[0].to_dict()
    saved.update(verified_grade='win', result_status='win', graded_at_utc='2099-01-02T00:00:00Z',
                 unlisted_private_note='private')
    private = client_view([saved], public_only=False)
    public = client_view([saved])
    evidence = {'proof_hash', 'ledger_type', 'watch_only', 'research_only', 'is_demo', 'source_mode',
                'model_probability_source', 'sports_analysis_supported', 'official_lock_ready', 'lock_blockers',
                'fallback_used', 'graded_at_utc', 'verified_grade', 'provider_verified'}
    assert evidence <= set(private)
    assert evidence.isdisjoint(public)
    assert 'unlisted_private_note' not in private and 'unlisted_private_note' not in public
    recovered, = csv.DictReader(StringIO(private.to_csv(index=False)))
    assert recovered['proof_id'] == saved['proof_id'] == public.iloc[0]['proof_id']
    assert proof_hash(recovered) == saved['proof_hash']
    after = datetime(2099, 1, 3, tzinfo=timezone.utc)
    report = review_calibration([recovered], now=after)
    assert report['scored'] == 1 and not report['missing_grade_times']
    conflict = dict(saved, result_status='loss')
    export = client_view([conflict, conflict], public_only=False).to_dict('records')
    assert len(export) == 2
    assert review_calibration(export[:1], now=after)['exclusions'] == {'conflict': 1}


def test_verified_future_lock_is_explicitly_pending_until_an_owner_records_a_result(tmp_path, monkeypatch):
    from autonomous_betting_agent import odds_lock_tools
    from autonomous_betting_agent.forecast_report import render_accuracy_html
    from autonomous_betting_agent.forecast_settlement import can_settle, settle_forecast
    from autonomous_betting_agent.storage import LocalStorage

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2025, 1, 1, 15, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(odds_lock_tools, "datetime", Clock)
    pending = official(pick(event_start_utc="2025-01-01T16:00:00Z")).iloc[0].to_dict()
    assert pending["result_status"] == "pending"
    storage = LocalStorage(tmp_path / "proof.sqlite", tmp_path / "csv")
    storage.save_row(pending)
    row = storage.load_rows()[0]
    assert can_settle(row)
    assert settle_forecast(storage, row["proof_id"], "loss", source_name="Results archive",
                           source_url="https://example.org/results/12", confirmed=True)
    storage.save_rows([pending])
    settled = storage.load_rows()[0]
    assert proof_hash(settled) == pending["proof_hash"]
    assert settled["grade"] == "loss" and settled["independently_verified"] is False
    report = review_calibration(storage.load_rows())
    assert report["scored"] == report["manual_grades"] == 1
    assert report["brier"] == pytest.approx(.62 ** 2)
    assert "Manually graded forecasts included: 1" in render_accuracy_html(report, "en")
    es = render_accuracy_html(report, "es")
    assert "resultado manual incluidos: 1" in es and "example.org" not in es
