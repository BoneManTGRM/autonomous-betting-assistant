"""Adversarial, synthetic temporal-validation and event-independence fixtures."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from autonomous_betting_agent.offline_learning_validation import run_offline_validation, validate_observation
from autonomous_betting_agent.walk_forward_backtest import run_walk_forward_backtest_rows
from tools.run_offline_learning_validation import _register_holdout


def at(day, hour=0):
    return (datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=day, hours=hour)).isoformat()


def record(day, **fields):
    return {
        "event_id": f"e{day}", "market_id": "regulation", "selection_id": "home",
        "sport": "synthetic", "market_type": "moneyline_2way", "decision_time": at(day),
        "prediction_recorded_at": at(day), "event_start": at(day, 1),
        "result_available_at": at(day, 3), "verified_at": at(day, 4), "outcome_verified": True,
        "raw_model_probability": .6, "baseline_probability": .95,
        "raw_probability_available_at": at(day), "baseline_probability_available_at": at(day),
        "raw_model_version": "raw", "baseline_model_version": "incumbent",
        "prediction_source": "test", "event_source": "test", "result_source": "test",
        "result_status": "win" if day % 5 < 3 else "loss", **fields,
    }


def evaluate(rows, train=75, held=100):
    return run_offline_validation(rows, train_before=at(train), holdout_from=at(held),
                                  evaluation_as_of=at(300))


def legacy(day, **changes):
    return dict({"event_id": f"e{day}", "locked_at_utc": at(day), "event_start_utc": at(day, 1),
                 "graded_at_utc": at(day, 4), "model_probability": .70, "decimal_price": 1.8,
                 "result_status": "win", "sport": "synthetic", "market_type": "h2h",
                 "bookmaker_count": 7, "data_quality": 85}, **changes)


def test_worse_calibration_cannot_pass_by_beating_a_weak_incumbent():
    # 40% training rate moves 60% down, away from the actual 60% held-out rate.
    rows = [record(day, result_status="win" if day % 5 < 2 else "loss") for day in range(75)]
    result = evaluate(rows + [record(day) for day in range(100, 250)])
    holdout = result["holdout"]
    assert holdout["raw"]["brier"] < holdout["candidate"]["brier"] < holdout["baseline"]["brier"]
    assert result["status"] == "INSUFFICIENT_EVIDENCE"
    assert holdout["uncertainty_vs_raw"]["brier_delta_ci95"][1] > 0
    assert result["promotion_allowed"] is False


def test_fresh_holdout_cannot_recycle_previous_development_or_training(tmp_path):
    db = tmp_path / "private.sqlite"
    _register_holdout(db, evaluate([record(50), record(90), record(120)]))
    for exposed in (50, 90):
        with pytest.raises(ValueError, match="already evaluated"):
            _register_holdout(db, evaluate([record(exposed), record(121)], train=10, held=20))
    _register_holdout(db, evaluate([record(50), record(90), record(121)]))


@pytest.mark.parametrize("fields", [
    {"provider_event_id": "provider-repeated"},
    {"prediction_id": "same-original-forecast"},
    {"home_team": "First", "away_team": "Second"},
])
def test_relabeling_a_fixture_cannot_supply_two_events(fields):
    first = record(110, **fields)
    other = dict(first, event_id="invented")
    report = evaluate([first, other])
    assert report["coverage"]["rejected_rows"] == 2
    assert report["partitions"]["holdout"]["unique_events"] == 0


def test_incompatible_market_outcomes_quarantine_the_event():
    home = record(110)
    away = dict(home, selection_id="away")
    assert evaluate([home, away])["coverage"]["rejected_rows"] == 2
    away["result_status"] = "loss"
    holdout = evaluate([home, away])["holdout"]
    assert holdout["raw"]["rows"] == 2
    assert holdout["raw"]["unique_events"] == 1
    assert holdout["uncertainty"]["blocks"] == 1


@pytest.mark.parametrize("changes", [
    {"event_start_utc": at(112)}, {"matched_result_event_start_utc": at(111)},
    {"audit_status": "quarantine"}, {"auto_result_status": "no_match"},
    {"matched_result_source": "manual"}, {"manual_grade": "win"},
    {"odds_audit_status": "failed"}, {"model_probability_source": "market-consensus"},
])
def test_conflicting_evidence_is_not_silently_accepted_by_direct_runner(changes):
    with pytest.raises(ValueError):
        validate_observation(record(110, **changes))


def test_duplicate_cannot_hide_an_edit_to_result_availability():
    original = record(110)
    changed = dict(original, result_available_at=at(110, 2))
    assert evaluate([original, changed])["coverage"]["rejected_rows"] == 2
    assert evaluate([original])["partition_sha256"] != evaluate([changed])["partition_sha256"]


def test_training_cannot_follow_prediction_recording_even_if_decision_is_later():
    item = record(110, prediction_recorded_at=at(50), raw_probability_available_at=at(50),
                  baseline_probability_available_at=at(50))
    assert evaluate([item])["coverage"]["rejected_rows"] == 1


@pytest.mark.parametrize("field", ["verified_at", "verified_at_utc", "result_available_at"])
def test_walk_forward_waits_until_the_grade_can_be_used(field):
    rows = [legacy(0, **{field: at(2)}), legacy(1), legacy(2)]
    report = run_walk_forward_backtest_rows(rows, train_size=2, test_size=1)
    assert report.fold_reports[0].train_rows == 1


@pytest.mark.parametrize("field", ["price_timestamp", "odds_timestamp", "raw_probability_available_at",
                                    "prediction_recorded_at"])
def test_late_quote_or_forecast_cannot_be_backfilled_into_legacy_lock(field):
    report = run_walk_forward_backtest_rows([legacy(0), legacy(1, **{field: at(2)})], train_size=1)
    assert report.total_test_rows == 0


def market_record(day, **changes):
    row = record(day, bookmaker="Test", decimal_odds=1.8, recommended=True, **changes)
    common = {"event_id": row["event_id"], "market_id": row["market_id"],
              "bookmaker": "Test", "snapshot_id": str(day), "available_at": row["decision_time"]}
    row["market_snapshot"] = {
        **common, "market_type": "moneyline_2way",
        "outcomes": [{**common, "selection_id": side, "decimal_odds": price}
                     for side, price in (("home", 1.8), ("away", 2.7))],
    }
    return row


def test_calibrator_cannot_get_review_from_cherry_picked_market_coverage():
    # Against the raw and incumbent 90% predictions the repair improves.
    # Against the 60% same-book price baseline it has no meaningful gain.
    rows = [market_record(i, raw_model_probability=.9, baseline_probability=.9) for i in range(250)]
    result = evaluate(rows)
    assert result["holdout"]["uncertainty"]["brier_delta_ci95"][1] < 0
    market = result["holdout"]["market_baseline"]
    assert market["uncertainty_vs_market"]["brier_delta_ci95"][1] >= 0
    assert result["status"] == "INSUFFICIENT_EVIDENCE"
    for row in rows:
        row["market_snapshot"]["outcomes"].pop()
    assert evaluate(rows)["status"] == "INSUFFICIENT_EVIDENCE"


def test_monthly_refit_cannot_use_results_after_earliest_frozen_prediction(monkeypatch):
    from autonomous_betting_agent import shadow_sport_validation as shadow
    original = shadow._fit
    observed = []

    def audit(train, test):
        observed.append(([row.event_id for row in train], [row.event_id for row in test]))
        return original(train, test)

    monkeypatch.setattr(shadow, "_fit", audit)
    # March 30 verification occurred after March 29 recording of the April decision.
    rows = [record(i) for i in range(75)] + [
        record(85, verified_at=at(89)),
        record(95, prediction_recorded_at=at(88), raw_probability_available_at=at(88),
               baseline_probability_available_at=at(88)),
    ]
    evaluate(rows)
    assert "e85" not in next(train for train, test in observed if "e95" in test)


def test_verification_ties_report_range_of_possible_losing_streaks():
    first = market_record(100, result_status="loss")
    loss = market_record(101, result_status="loss", verified_at=at(102, 5))
    win = market_record(102, result_status="win", verified_at=at(102, 5))
    report = evaluate([first, loss, win])["holdout"]["straight_economics"]
    assert report["max_losing_streak"] is None
    assert report["max_losing_streak_bounds"] == [1, 2]
    tied = evaluate([loss, win])["holdout"]["straight_economics"]
    assert tied["max_losing_streak"] == 1
    assert tied["max_losing_streak_bounds"] == [1, 1]


def test_legacy_walk_forward_combines_aliases_before_reserving_test_events():
    rows = [legacy(0), legacy(1, event_id="A"), legacy(2, event_id="B"),
            legacy(3, event_id="B", provider_event_id="A")]
    report = run_walk_forward_backtest_rows(rows, train_size=1, test_size=1)
    assert report.total_test_rows == 1


def test_simultaneous_streak_bounds_match_exhaustive_small_paths():
    from itertools import permutations, product
    from autonomous_betting_agent.shadow_sport_validation import _streak_bounds
    for batches in product(((1, 0), (0, 2), (1, 2), (2, 1)), repeat=3):
        ordered = [set(permutations("W" * w + "L" * l)) for w, l in batches]
        maxima = [max(map(len, "".join("".join(part) for part in path).split("W")))
                  for path in product(*ordered)]
        assert _streak_bounds(batches) == (min(maxima), max(maxima))


def test_other_sports_cannot_supply_missing_decision_blocks_for_one_scope():
    rows = []
    for sport in ("first", "second"):
        for day in [*range(60), *range(100, 200)]:
            event = sport + str(day)
            grade = "win" if day % 2 else "loss"
            decisions = [day, 100] if day >= 100 and sport == "first" else [day]
            for index, lock in enumerate(decisions):
                row = market_record(lock, sport=sport, event_id=event, market_id=f"regulation-{index}",
                                    event_start=at(day, 1), result_available_at=at(day, 3), verified_at=at(day, 4),
                                    result_status=grade, raw_model_probability=.85, baseline_probability=.85)
                # Each independent event contributes one block, assigned to
                # its earliest decision even when another market was added later.
                row["market_snapshot"]["outcomes"][1]["decimal_odds"] = 10.2
                rows.append(row)
    challenger = evaluate(rows)["sport_challenger"]
    assert challenger["matched_market"]["paired_deltas"]["market"]["brier_delta_ci95"][1] < 0
    assert challenger["status"] == "INSUFFICIENT_EVIDENCE"
    assert [item["decision_day_blocks"] for item in challenger["scopes"]] == [1, 100]


@pytest.mark.parametrize("overrides", [
    {"graded_at_utc": "", "verified_at": "2099-01-01T00:00:00Z"},
    {"matched_result_source": "manual"}, {"result_source": "manual"},
    {"outcome_verified": False}, {"independently_verified": False},
    {"model_probability": None, "confidence_probability": .96},
])
def test_legacy_diagnostic_cannot_upgrade_disallowed_sources(overrides):
    report = run_walk_forward_backtest_rows([legacy(0), legacy(1, **overrides)], train_size=1)
    assert report.total_test_rows == 0
