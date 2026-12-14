"""Leakage and denominator checks for the offline walk-forward command."""
from datetime import datetime, timedelta, timezone

import pytest

from autonomous_betting_agent import walk_forward_backtest as walk


def stamp(day, hour):
    return (datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(days=day, hours=hour)).isoformat()


def pick(day, **changes):
    row = {
        "locked_at_utc": stamp(day, 10), "event_start_utc": stamp(day, 12), "graded_at_utc": stamp(day, 15),
        "proof_id": f"lock-{day}", "event_id": f"fixture-{day}", "market_type": "h2h", "sport": "synthetic",
        "model_probability": .70, "decimal_price": 1.8, "bookmaker_count": 7, "data_quality": 85,
        "verified_grade": "win",
    }
    return dict(row, **changes)


def test_training_requires_earlier_known_settlements_from_different_events(monkeypatch):
    rows = [
        pick(0, verified_grade="loss"), pick(1, graded_at_utc=""), pick(2, graded_at_utc=stamp(6, 10)),
        pick(3, graded_at_utc=stamp(6, 11)), pick(4, event_id="fixture-6"), pick(5, verified_grade="push"),
        pick(6, closing_line_value=0.08, clv=.10, clv_history_score=.20, profile_accuracy_score=99),
    ]
    original = walk.apply_calibration

    def inspect(targets, history):
        assert [row["result"] for row in history] == ["loss"]
        assert all(not ({"verified_grade", "result", "closing_line_value", "clv", "clv_history_score",
                         "profile_accuracy_score"} & row.keys()) for row in targets)
        return original(targets, history)

    monkeypatch.setattr(walk, "apply_calibration", inspect)
    report = walk.run_walk_forward_backtest_rows(rows[::-1], train_size=6, test_size=1)
    assert report.fold_reports[0].train_rows == 1
    assert report.aggregate_wins == 1


def test_overlapping_windows_count_each_decision_once_and_keep_original_grade():
    rows = [pick(i, verified_grade=0 if 4 <= i < 7 else 1) for i in range(12)]
    report = walk.run_walk_forward_backtest_rows(rows, train_size=3, test_size=5, step_size=1)
    assert report.total_test_rows == report.total_selected_rows == 9
    assert (report.aggregate_wins, report.aggregate_losses, report.max_losing_streak) == (6, 3, 3)
    assert report.aggregate_roi == .2
    assert sum(f.test_rows for f in report.fold_reports) == 9


def test_no_promotion_of_watch_or_post_event_signal_into_an_acceptance():
    # Four agreements but below the score threshold. Positive CLV could tip this over.
    candidate = pick(1, model_probability=.68, data_quality=80, edge=.9,
                     closing_line_value=.10, line_movement_strength=100)
    report = walk.run_walk_forward_backtest_rows([pick(0), candidate], train_size=1, min_selected_per_fold=3)
    assert report.total_test_rows == 1
    assert report.total_selected_rows == 0
    assert report.aggregate_roi is None and report.fold_reports[0].brier_score is None


def test_later_model_and_closing_price_never_replace_the_original_forecast_or_price():
    row = pick(1, raw_model_probability="70%", model_probability=.13, calibrated_probability=.02,
               decimal_price=2.1, closing_price=1.2, edge=-.2, clv=-.5)
    report = walk.run_walk_forward_backtest_rows([pick(0), row], train_size=1)
    assert report.aggregate_wins == 1 and report.aggregate_roi == 1.1
    assert report.fold_reports[0].brier_score == .09
    assert row["calibrated_probability"] == .02


@pytest.mark.parametrize("changes", [
    {"locked_at_utc": None, "date": stamp(1, 10)}, {"locked_at_utc": "2025-01-02T10:00:00"},
    {"locked_at_utc": stamp(1, 12)}, {"pick_time": stamp(1, 11)}, {"graded_at_utc": "n/a"},
    {"graded_at_utc": stamp(1, 12)}, {"graded_at_utc": "2099-01-01T00:00:00Z"},
    {"result": "loss"}, {"result_status": "pending"}, {"probability": .8},
    {"decimal_price": float("inf")}, {"best_price": 2.1}, {"entry_odds": 2.2},
    {"model_probability": None, "calibrated_probability": .9}, {"raw_model_probability": "invalid"},
    {"decimal_price": None, "closing_price": 2.0},
])
def test_ambiguous_or_unusable_rows_do_not_enter_either_sample(changes):
    report = walk.run_walk_forward_backtest_rows([pick(0), pick(1, **changes)], train_size=1)
    assert report.folds == 0 and report.status == "FAIL"


def test_legacy_missing_grade_times_can_only_describe_prior_results():
    rows = [pick(day, graded_at_utc=None) for day in range(35)]
    report = walk.run_walk_forward_backtest_rows(rows, train_size=5, test_size=10)
    assert report.aggregate_wins == 30
    assert all(fold.train_rows == 0 for fold in report.fold_reports)
    assert report.status == "WATCH"
    assert any("Descriptive" in action for action in report.required_actions)


def test_conflicting_lock_or_selection_copies_are_excluded_before_outcome_filter():
    rows = [pick(0), pick(1), pick(2, proof_id="lock-1", verified_grade="pending"),
            pick(3, prediction="Away"), pick(4, prediction="Away", event_id="fixture-3"), pick(5)]
    report = walk.run_walk_forward_backtest_rows(rows, train_size=1)
    assert report.total_test_rows == 1


def test_strict_csv_input_and_advancing_windows(tmp_path):
    path = tmp_path / "test.csv"
    path.write_text("grade,Grade\nwin,loss\n")
    with pytest.raises(ValueError, match="headers"):
        walk.run_walk_forward_backtest_csv(path)
    for step in (0, -1):
        with pytest.raises(ValueError, match="step_size"):
            walk.run_walk_forward_backtest_rows([], step_size=step)


def test_pass_requires_independent_earlier_grades_and_enough_real_acceptances():
    rows = [pick(day) for day in range(35)]
    report = walk.run_walk_forward_backtest_rows(rows, train_size=5, test_size=10)
    assert report.status == "PASS"
    assert all(fold.train_rows == 5 for fold in report.fold_reports)
    for field, value in (("model_probability_source", "market_baseline_only"),
                         ("sports_analysis_supported", "False"), ("agent_decision", "research_watch"),
                         ("source_action", "no bet"), ("research_only", True), ("ledger_type", "quarantine"),
                         ("model_probability_source", "market consensus"), ("local_duplicate_copy", True)):
        research = [dict(row, **{field: value}) for row in rows]
        report = walk.run_walk_forward_backtest_rows(research, train_size=5, test_size=10)
        assert report.status != "PASS" and report.total_selected_rows == 0
