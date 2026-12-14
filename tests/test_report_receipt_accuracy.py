"""Check that settlement evidence and report-only metrics agree across exports."""
import copy
import json

import pandas as pd
import pytest

from autonomous_betting_agent.report_accounting import INPUT_FIELD, accounting_result
from autonomous_betting_agent.report_learning_layer import (
    CalibrationRule, apply_learning_layer, calibration_audit, probability_bucket, summarize_group,
)
from autonomous_betting_agent.report_studio_service import ReportStudioFilters, build_report_studio_cards
from autonomous_betting_agent.report_summary import append_report_summary_columns, build_report_summary_table


def card(**fields):
    return dict({"event": "A vs B", "prediction": "A", "sport": "MLB", "model_probability": .72,
                 "odds_source": "The Odds API", "decimal_price": 2, "stake_units": 1, "result": "win"}, **fields)


def studio(rows):
    return build_report_studio_cards(rows, ReportStudioFilters(include_sports_context=False), source_note="uploaded:sample")[-1]


@pytest.mark.parametrize("grade", [-1, -1.0, "-1", "-1.0", "0", "0.00", False, "graded-loss"])
def test_legacy_losses_keep_their_sign(grade):
    receipt = accounting_result(card(result=grade, fees_units=.05))
    assert receipt["result_status"] == "LOSS"
    assert receipt["profit_units"] == pytest.approx(-1.05)


@pytest.mark.parametrize("fields", [
    {"stake_units": "1,20"}, {"fees_units": "0,05"}, {"profit_units": "2,40"},
    {"decimal_price": "1,800"}, {"decimal_price": 1.8, "odds_at_pick": 2},
    {"stake_units": "1_000"}, {"profit_units": 1e-10, "net_units": -1e-10},
    {"result": "pending", "profit_units": 1}, {"result": -1, "verified_result": "win"},
    {"stake_units": "1e-500"}, {"profit_units": 1, "unit_profit": .8},
])
def test_unreliable_receipts_cannot_create_settled_profit(fields):
    receipt = accounting_result(card(**fields))
    assert receipt["report_accounting_quarantined"]
    assert receipt["profit_units"] is None


def test_net_receipt_takes_precedence_but_conflicting_quotes_exclude_calibration():
    receipt = accounting_result(card(result="1.00", unit_profit=.9, fees_units=.1, odds_at_pick=3))
    assert receipt["result_status"] == "WIN"
    assert receipt["profit_units"] == .9
    assert receipt["report_profit_basis"] == "explicit_net_profit"
    assert receipt["report_accounting_quarantined"]


def test_derived_profit_does_not_round_a_small_stake_to_zero():
    receipt = accounting_result(card(stake_units=1e-14, fees_units=1e-15))
    assert receipt["profit_units"] == pytest.approx(9e-15, abs=1e-25)


@pytest.mark.parametrize("cached", [
    json.dumps({"result": "win", "profit_units": 100, "stake_units": 1}),
    json.dumps({"result": "loss", "stake_units": 1, "fees_units": 4}),
    json.dumps({"result": "loss", "profit_units": -500, "stake_units": 1}),
    "{", "[]", '{"result":"win","result":"loss","stake_units":1}',
])
def test_stale_or_invalid_imported_snapshot_cannot_override_visible_cells(cached):
    row = card(result="loss", report_accounting_input_json=cached)
    original = copy.deepcopy(row)
    first = studio([row])
    for frame in (first, apply_learning_layer(first), studio(first)):
        item = frame.iloc[0]
        assert item["report_accounting_quarantined"]
        assert "conflicting_accounting_snapshot" in item["report_accounting_issues"]
        assert pd.isna(item["profit_units"])
        assert not item["learning_ready"] and not item["official_publish_ready"]
        assert item["report_lane"] != "best_play"
    assert row == original


def test_valid_studio_snapshot_round_trip_preserves_basis_and_ambiguous_aliases():
    row = card(event="C vs D", result=-1, units=3, recommended_stake_units=3)
    del row["stake_units"]
    before = studio([card(fees_units=.1), row]).sort_values("event")
    after = studio(before).sort_values("event")
    assert after[INPUT_FIELD].tolist() == before[INPUT_FIELD].tolist()
    assert not after["report_accounting_quarantined"].any()
    assert after["report_profit_basis"].tolist() == ["derived_after_explicit_fees", "unavailable"]
    assert after.iloc[0]["profit_units"] == pytest.approx(.9)
    assert pd.isna(after.iloc[1]["profit_units"])


def test_decision_baseline_uses_each_implied_probability_and_ignores_push_price():
    frame = pd.DataFrame({"sport": "MLB", "result_status": ["WIN", "LOSS", "PUSH"],
                          "profit_units": [4, -1, 0], "report_stake_units": [1, 1, 1],
                          "decimal_price": [5, 1.1, 200]})
    summary = summarize_group(frame, "sport", rule=CalibrationRule(min_sample=2)).iloc[0]
    assert summary["roi"] == 1
    assert summary["win_rate"] == .5
    assert summary["mean_implied_probability"] == pytest.approx((1/5 + 1/1.1)/2)
    assert summary["suggestion"] != "Research upgrade candidate"


def test_integer_totals_cannot_wrap_and_a_complete_sample_can_qualify():
    frame = pd.DataFrame({"sport": "MLB", "result_status": ["WIN", "WIN"],
                          "profit_units": [6 * 10**18] * 2, "report_stake_units": [3 * 10**18] * 2,
                          "decimal_price": [3, 3]})
    summary = summarize_group(frame, "sport", rule=CalibrationRule(min_sample=2)).iloc[0]
    assert summary["roi"] == 2
    assert summary["suggestion"] == "Research upgrade candidate"


@pytest.mark.parametrize("price", [None, float("inf"), 1, -2])
def test_unusable_decision_price_never_justifies_an_upgrade(price):
    frame = pd.DataFrame({"sport": "MLB", "result_status": ["WIN", "WIN"], "profit_units": [1, 1],
                          "report_stake_units": [1, 1], "decimal_price": [2, price]})
    summary = summarize_group(frame, "sport", rule=CalibrationRule(min_sample=2)).iloc[0]
    assert pd.isna(summary["mean_implied_probability"])
    assert summary["suggestion"] != "Research upgrade candidate"


def test_blocked_cards_are_excluded_from_all_calibration_tables():
    frame = pd.DataFrame([card(), card(sport="tennis"), card(model_probability=float("nan")),
                          card(odds_source="api limit"), card(result="pending")])
    frame["model_market_edge"] = -.05
    audit = calibration_audit(frame)
    assert len(audit["negative_edge_winners"]) == 1
    assert audit["by_sport"]["sample_size"].sum() == 1
    assert probability_bucket(.35) == "below 50%"
    assert probability_bucket(float("inf")) == "unknown"


def test_playable_counts_ignore_summary_metadata_and_client_visibility():
    rows = [
        {"event": "A", "official_publish_ready": True},
        {"event": "B", "client_report_ready": True, "consumer_action": "Watchlist"},
        {"event": "C", "advisory_status": "not playable"},
        {"event": "D", "publish_ready": True, "report_accounting_quarantined": True},
        {"event": "E", "report_lane": "no_play", "publish_ready": True},
        {"event": "F", "publish_ready": True, "official_publish_ready": False},
        {"event": "G", "client_report_ready": True, "report_lane": "research"},
    ]
    for source in (rows, append_report_summary_columns(rows)):
        summary = build_report_summary_table(source)
        assert summary["report_summary_playable_count"] == 1
        assert summary["report_summary_blocked_count"] == 3
        assert summary["report_summary_watchlist_count"] == 1


def test_summary_counts_distinct_ids_and_summarizes_finite_clv_including_zero():
    rows = [{"event": "Repeat", "event_id": "a", "clv": "10%"},
            {"event": "Repeat", "event_id": "b", "clv": 0},
            {"event": "Repeat", "event_id": "b", "clv": float("inf")}]
    table = build_report_summary_table(rows)
    assert table["report_summary_unique_events"] == 2
    assert "2 rows; average=0.050" in table["report_summary_clv_summary"]
