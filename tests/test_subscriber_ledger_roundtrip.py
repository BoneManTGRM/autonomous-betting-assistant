"""Regression tests for subscriber receipts and operator CSV restoration."""
import csv
import io
import json

import pytest

from autonomous_betting_agent import subscriber_ledger as ledger


def receipt(**updates):
    return dict({"subscriber_id": "A", "event_id": "event-1", "result": "win",
                 "stake": 20, "odds_taken": 3}, **updates)


def build(**fields):
    return ledger.build_subscriber_ledger_reports("local", [receipt(**fields)])


@pytest.mark.parametrize("updates", [
    {"decimal_price": 1.6}, {"american_odds": -120}, {"odds": "NaN"},
    {"result": "pending", "profit_loss": 10}, {"result": "loss", "odds_taken": "NaN"}, {"profit_loss": "9", "odds_taken": 0},
    {"result": "pending", "odds_taken": "", "american_odds": "50000%"},
    {"odds_taken": "", "american_odds": -120, "odds_american": 120},
    {"stake": "1,20"}, {"odds_taken": "1,900"}, {"american_price": -150}, {"fees_units": "0,30"}, {"profit_loss": "2,40"},
    {"profit_basis": "derived_before_unspecified_fees", "profit_loss": "NaN"},
    {"profit_basis": "derived_before_unspecified_fees", "profit_loss": "40", "profit_units": "40"},
    {"amount": "30", "actual_stake_units": 20, "stake_units": 20, "wagered_stake_units": 20},
])
def test_invalid_or_inconsistent_terms_block_ledger_instead_of_using_first_value(updates):
    report = build(**updates)
    assert report["ledger_status"] == ledger.BLOCKED
    assert report["ledger_rows"][0]["accounting_quarantined"]
    assert report["global_summary"]["roi"] is None
    json.dumps(report, allow_nan=False)


def test_visible_loss_cannot_be_replaced_by_a_stale_report_studio_snapshot():
    stale = json.dumps({"result": "win", "stake_units": 1000, "odds_at_pick": 3})
    report = build(result="loss", report_accounting_input_json=stale)
    assert report["ledger_status"] == ledger.BLOCKED
    assert report["ledger_rows"][0]["result"] == "loss"
    assert report["global_summary"]["profit_loss"] is None


def test_equivalent_american_and_decimal_quotes_and_agreeing_receipts_are_accepted():
    report = build(odds_taken=1.909091, american_odds=-110, stake_units=20, amount=20, fees_units=.2)
    assert report["ledger_status"] == ledger.READY
    assert report["ledger_rows"][0]["odds_taken"] == 1.909091
    assert report["global_summary"]["profit_loss"] == pytest.approx(17.98182)


def test_private_csv_roundtrip_preserves_text_ids_signed_numbers_and_hash():
    report = build(event_id="-7", ledger_id="@01", subscriber_name="'Ana", selection="=A1",
                   source_recommendation_id="'=literal", line=-1.5, result="loss")
    exported = ledger.export_ledger_rows_csv(report)
    [raw] = csv.DictReader(io.StringIO(exported))
    assert raw["selection"] == "'=A1" and raw["event_id"] == "'-7"
    assert float(raw["profit_loss"]) == -20 and float(raw["line"]) == -1.5
    restored = ledger.build_subscriber_ledger_reports_from_text("local", exported)
    assert restored["ledger_hash"] == report["ledger_hash"]
    assert ledger.export_ledger_rows_csv(restored) == exported


def test_external_csv_literal_apostrophes_stay_literal_and_csv_helpers_restore_signed_strings():
    source = "subscriber_id,event_id,selection,result,stake,american_odds\nA,'-7,'=A1,win,10,+125"
    report = ledger.build_subscriber_ledger_reports_from_text("local", source)
    [row] = report["ledger_rows"]
    assert row["event_id"] == "'-7" and row["selection"] == "'=A1"
    assert row["profit_loss"] == 12.5
    signed = ledger.csv_from_rows([receipt(odds_taken="", american_odds="-120", result="-1")])
    restored = ledger.build_subscriber_ledger_reports_from_text("local", signed)
    assert restored["ledger_status"] == ledger.READY
    assert restored["global_summary"]["profit_loss"] == -20


@pytest.mark.parametrize("updates", [
    {"workspace": "foreign"}, {"workspace_id": "local", "aba_test_window_id": "foreign"},
    {"game_id": "other"}, {"provider_event_id": "other"}, {"manual_event_id": "other"},
])
def test_scope_and_event_alias_conflicts_do_not_enter_totals(updates):
    report = build(**updates)
    assert report["ledger_status"] == ledger.BLOCKED
    assert report["ledger_row_count"] == 0


def test_event_schedule_takes_precedence_over_upload_and_lock_dates():
    start = "2026-01-02T07:00:00Z"
    report = build(date="2026-01-01", event_start_utc=start, created_at="2025-12-31")
    assert report["ledger_rows"][0]["date"] == start
    undated = build(locked_at_utc=start, created_at="2026-01-01")
    assert undated["ledger_rows"][0]["date"] == ""


def test_explicit_event_key_allowed_but_unmatched_labels_and_old_digests_need_review():
    fields = {"date": "2026-01-01", "event": "A vs B", "sport": "soccer"}
    prior_id = ledger.stable_hash("event", {**fields, "event": "a vs b"}, 16)
    for value in ("", "unknown", prior_id):
        report = build(event_id=value, **fields)
        assert report["ledger_status"] == ledger.REVIEW
        assert report["global_summary"]["unique_event_count"] == 0
        assert report["ledger_rows"][0]["event_id"] == ""
    assert build(event_id="", event_key="event_123", **fields)["ledger_rows"][0]["event_id"] == "event_123"


def test_duplicate_ledger_ids_for_case_variants_of_a_subscriber_are_ambiguous():
    report = ledger.build_subscriber_ledger_reports("local", [
        receipt(ledger_id="r1"), receipt(ledger_id="r1", subscriber_id="a"),
    ])
    assert report["ledger_status"] == ledger.BLOCKED
    assert report["ledger_rows"] == []


def test_small_receipts_and_cancellation_of_large_totals_do_not_round_to_zero():
    summary = build(stake=1e-8)["global_summary"]
    assert summary["stake"] == 1e-8 and summary["profit_loss"] == 2e-8
    rows = [receipt(ledger_id="r1", stake=1e20, profit_loss=1e20),
            receipt(ledger_id="r2", stake=1, profit_loss=1),
            receipt(ledger_id="r3", stake=1e20, result="loss", profit_loss=-1e20)]
    report = ledger.build_subscriber_ledger_reports("local", rows)
    assert report["global_summary"]["profit_loss"] == 1
    assert report["global_summary"]["roi"] > 0
    for row in rows:
        row["stake"] = 1e308
    overflow = ledger.build_subscriber_ledger_reports("local", rows)
    assert overflow["global_summary"]["stake"] is None
    assert overflow["global_summary"]["roi"] is None
    json.dumps(overflow, allow_nan=False)


def test_workspace_and_price_column_variants_cannot_bypass_scope_or_duplicate_checks():
    for source in (
        "workspace ID,subscriber_id,event_id,stake,result\nforeign,A,E,2,loss",
        "subscriber_id,event_id,odds taken,odds_taken,stake,result\nA,E,3,2,1,win",
        "subscriber_id,event_id,stake,result,aba_csv_escaping\nA,E,2,loss,unrecognized",
    ):
        report = ledger.build_subscriber_ledger_reports_from_text("local", source)
        assert report["ledger_status"] == ledger.BLOCKED
        assert not report["ledger_rows"]


def test_distinct_ledger_entries_share_an_event_regardless_of_id_casing():
    report = ledger.build_subscriber_ledger_reports("local", [
        receipt(event_id="EVENT-1", ledger_id="1"), receipt(event_id="event-1", ledger_id="2"),
    ])
    assert report["ledger_row_count"] == 2
    assert report["unique_event_count"] == 1
