"""Synthetic reference calculations and invariants for observation-only research."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pandas as pd
import pytest

from autonomous_betting_agent.ensemble_agreement import score_ensemble_row
from autonomous_betting_agent.offline_learning_validation import run_offline_validation, validate_observation
from autonomous_betting_agent.sport_specific_models import build_sport_specific_decisions
from autonomous_betting_agent.walk_forward_backtest import run_walk_forward_backtest_rows
from autonomous_betting_agent.walk_forward_lab import walk_forward_validate


def timestamp(day, minutes=0):
    return (datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=day, minutes=minutes)).isoformat()


def observation(day, **kwargs):
    identity = {"market_id": "regulation", "event_id": str(day), "bookmaker": "fixture"}
    snapshot = {**identity, "snapshot_id": "test", "available_at": timestamp(day)}
    feature = {"available_at": timestamp(day), "source": "synthetic", "value": day % 3}
    return {
        **identity, "market_type": "moneyline_2way", "selection_id": "home",
        "sport": "baseball", "league": "synthetic", "prediction_recorded_at": timestamp(day),
        "decision_time": timestamp(day), "event_start": timestamp(day, 60),
        "outcome_verified": True, "result_status": "loss" if day % 3 else "win",
        "result_available_at": timestamp(day, 150), "verified_at": timestamp(day, 160),
        "raw_model_probability": .6, "baseline_probability": .7, "raw_model_version": "r1",
        "baseline_model_version": "b1", "raw_probability_available_at": timestamp(day),
        "baseline_probability_available_at": timestamp(day), "prediction_source": "synthetic",
        "event_source": "synthetic", "result_source": "synthetic", "decimal_odds": 2.,
        "features": {"starter_rating": feature, "bullpen_workload": feature},
        "market_snapshot": {**snapshot, "market_type": "moneyline_2way", "outcomes": [
            {**snapshot, "selection_id": side, "decimal_odds": 2.} for side in ("home", "away")]},
        "closing_quote": {**identity, "selection_id": "home", "decimal_odds": 1.6,
                          "available_at": timestamp(day, 59), "is_close": True},
        "recommended": True, **kwargs,
    }


def run(rows):
    return run_offline_validation(rows, train_before=timestamp(80), holdout_from=timestamp(100),
                                  evaluation_as_of=timestamp(210))


def test_sport_shadow_duplicate_features_frozen_test_and_permutation():
    rows = [observation(i) for i in range(200)]
    report = run(rows)
    json.dumps(report, allow_nan=False)
    result = report["sport_challenger"]
    assert result["promotion_allowed"] is False
    assert result == run(list(reversed(rows)))["sport_challenger"]
    fit = result["scopes"][0]["fit"]
    assert list(fit["transforms"]) == ["starter_rating"]
    assert result["development_walk_forward"]["rows"] == 20
    assert result["scored_rows"] == result["matched_market"]["rows"] == 100
    assert result["matched_market"]["market"]["brier"] == .25
    assert result["matched_market"]["shadow"]["brier"] < .25
    assert result["matched_market"]["paired_deltas"]["market"]["blocks"] == 100
    for row in rows[80:]:
        row["result_status"] = "loss"
    changed = run(rows)["sport_challenger"]
    assert changed["scopes"][0]["fit"] == fit
    assert changed["status"] == "INSUFFICIENT_EVIDENCE"


def test_training_and_scoring_coverage_missing_features_or_market_never_imputed():
    train = [observation(i) for i in range(50)]
    assert run(train[:-1])["sport_challenger"]["status"] == "INSUFFICIENT_EVIDENCE"
    result = run(train + [observation(100, features={}), observation(101, market_snapshot=None),
                          observation(102, sport="tennis"), observation(103)])
    challenger = result["sport_challenger"]
    assert challenger["scored_rows"] == 2
    assert challenger["matched_market"]["rows"] == 1
    assert challenger["scopes"][1]["fit"]["reason"] == "insufficient diverse training events"
    assert result["monitoring"]["features_available"]["starter_rating"] == 3
    assert result["holdout"]["market_baseline"]["baseline_on_same_rows"]["rows"] == 3
    assert challenger["status"] == "INSUFFICIENT_EVIDENCE"


def test_walk_forward_does_not_use_unverified_development_outcomes():
    # A February verification becomes available in April. March decisions
    # cannot learn it even if its result was supplied in the input file.
    rows = [observation(i) for i in range(49)] + [
        observation(80, verified_at=timestamp(102)), observation(95)]
    # Fifty train events are needed before even the shadow runner is enabled.
    rows.append(observation(50, sport="tennis"))
    result = run(rows)["sport_challenger"]["development_walk_forward"]
    assert result["rows"] == 0
    rows[-3]["verified_at"] = timestamp(80, 160)
    assert run(rows)["sport_challenger"]["development_walk_forward"]["rows"] == 1


def test_price_economics_and_unknown_decisions():
    rows = [observation(i) for i in range(100, 103)] + [observation(103, recommended=False)]
    report = run(rows)["holdout"]["straight_economics"]
    assert report["priced_events"] == 3
    assert report["recommendation_coverage"] == .75
    assert report["abstentions"] == 1
    assert report["mean_price_clv"] == pytest.approx(.25)
    assert report["unit_roi"] == pytest.approx(-1/3)
    assert report["win_rate"] == pytest.approx(1/3)
    assert report["max_drawdown_units"] == report["max_losing_streak"] == 2
    del rows[-1]["recommended"]
    rows[0]["decimal_odds"] = 2.1
    rows[1]["closing_quote"]["available_at"] = timestamp(101, 61)
    rows[2]["closing_quote"]["bookmaker"] = "other"
    report = run(rows)["holdout"]["straight_economics"]
    assert report["priced_recommendations"] == 2
    assert report["mean_price_clv"] is report["recommendation_coverage"] is None


@pytest.mark.parametrize("change", [
    {"grading_match_status": "no_match"}, {"grading_match_status": "protected_existing_win"},
    {"training_allowed": False}, {"independently_verified": False},
    {"manual_grade": "loss"}, {"grade_source": "manual"}, {"ticket_type": "parlay"},
    {"ticket_type": "chain"}, {"model_probability_source": "market baseline only"},
    {"result_event_id": "incorrect"}, {"result_available_at": timestamp(1, 60)},
    {"prediction_recorded_at": timestamp(1, -1)}, {"recommended": "true"},
])
def test_invalid_claims_are_quarantined(change):
    with pytest.raises(ValueError):
        validate_observation(observation(1, **change))


@pytest.mark.parametrize("kind, sides, line", [
    ("total_2way", ("over", "under"), 6.5), ("spread_2way", ("home", "away"), -2.5),
])
def test_exact_lines_for_market_benchmark(kind, sides, line):
    row = observation(1, market_type=kind, selection_id=sides[0], line=line)
    snapshot = row["market_snapshot"]
    snapshot.update(market_type=kind, line=line)
    for index, q in enumerate(snapshot["outcomes"]):
        q.update(selection_id=sides[index], line=-line if index and line < 0 else line)
    assert validate_observation(row).market_probability == .5
    snapshot["outcomes"][1]["line"] = line + 1
    assert validate_observation(row).market_probability is None


def test_ranker_is_invariant_to_closing_prices_and_respects_percent_units():
    signals = {"edge": .2, "model_probability": .78, "data_quality": 100, "bookmaker_count": 10,
               "market_support_score": 100}
    for change in ({"edge": "1%"}, {"model_probability": "1%"}, {"bookmaker_count": float("inf"),
                  "edge": float("nan")}, {"edge": -.1}):
        assert score_ensemble_row({**signals, **change})["ensemble_status"] != "ACCEPT"
    assert score_ensemble_row(signals)["ensemble_status"] == "ACCEPT"
    for clv in (-100, 100):
        assert score_ensemble_row(dict(signals, clv=clv))["ensemble_score"] == score_ensemble_row(signals)["ensemble_score"]


def test_legacy_replay_ignores_undated_and_late_results_and_separates_events():
    rows = [dict(event_id=str(i), sport="football", market_type="h2h", model_probability=.7,
                 event_start_utc=timestamp(i, 60), prediction_timestamp=timestamp(i),
                 decimal_price=1.8, result_status="loss", bookmaker_count=7, data_quality=85)
            for i in range(55)]
    report = walk_forward_validate(pd.DataFrame(rows))
    assert (report.walk_forward_probability == .7).all()
    assert (report.train_rows_before_pick == 0).all()
    assert not build_sport_specific_decisions(pd.DataFrame(rows)).sport_segment_resolved_rows.any()
    for i, row in enumerate(rows):
        row["graded_at_utc"] = timestamp(i, 120)
    rows[0]["graded_at_utc"] = timestamp(55)
    report = walk_forward_validate(pd.DataFrame(rows))
    assert report.iloc[-1].train_rows_before_pick == 53
    assert report.iloc[-1].walk_forward_probability < .7
    rows.extend([dict(rows[-1], prediction="other side")])
    report = run_walk_forward_backtest_rows(rows, train_size=50, test_size=2)
    assert report.total_test_rows == 5


def test_holdout_registration_survives_restart_and_rejects_partial_reuse_atomically(tmp_path):
    from tools.run_offline_learning_validation import _register_holdout
    registry = tmp_path / "private.db"
    _register_holdout(registry, run([observation(105)]))
    with pytest.raises(ValueError, match="already evaluated"):
        _register_holdout(registry, run([observation(105, result_status="loss"), observation(106)]))
    _register_holdout(registry, run([observation(106)]))


def test_market_snapshot_identity_changes_are_quarantined():
    row = observation(110)
    other = observation(110)
    other["market_snapshot"]["snapshot_id"] = "new"
    for quote in other["market_snapshot"]["outcomes"]:
        quote["snapshot_id"] = "new"
    assert run([row, other])["coverage"]["rejected_rows"] == 2


def test_fusion_validator_and_exposure_keep_one_percent():
    from autonomous_betting_agent import bankroll_exposure, prediction_validator, multi_source_fusion
    for module in (bankroll_exposure, prediction_validator, multi_source_fusion):
        assert module.parse_probability("1%") == .01
    assert multi_source_fusion.fuse_row({"model_probability": "1%"}).final_probability == .01
    row = dict(model_probability="1%", best_price=2, edge=.4, ensemble_status="ACCEPT")
    assert bankroll_exposure.apply_bankroll_exposure([row])[0]["bankroll_action"] == "REJECT"


def test_final_csv_cannot_publish_an_unverified_market_even_when_forced(tmp_path):
    import csv
    from autonomous_betting_agent.bankroll_exposure import BankrollPolicy
    from autonomous_betting_agent.final_pick_pipeline import run_final_pick_pipeline
    source = tmp_path / "input.csv"
    source.write_text("event,market,selection,best_price,model_probability,edge,data_quality,bookmaker_count\n"
                      "A at B,h2h,A,2.0,0.9,0.4,100,10\n")
    report = run_final_pick_pipeline(predictions_csv=source, output_dir=tmp_path / "out",
                                     validation_policy=None,
                                     bankroll_policy=BankrollPolicy(require_ensemble_accept=False))
    assert report.final_bets == 0
    with open(report.outputs.rejected_picks_csv) as exported:
        row = next(csv.DictReader(exported))
        assert "verification_gate_rejected" in row["do_not_bet_reason"]
        assert float(row["recommended_stake_units"]) == 0
        assert float(row["model_probability"]) == .9
        assert float(row["shadow_final_probability"]) != .9
