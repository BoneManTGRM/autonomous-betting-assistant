import csv
import io
import json
from pathlib import Path

import pandas as pd
import pytest

from autonomous_betting_agent import commercial_platform_tools, subscriber_ledger as ledger


def row(**fields):
    return {"subscriber_id": "first", "event_id": "match", "result_status": "win",
            "stake_units": 10, "decimal_price": 2.5, **fields}


def test_actual_proof_columns_and_realized_net_profit():
    proof = row(test_window_id="current", event_start_utc="2026-10-01", proof_id="receipt",
                prediction="first team", bookmaker="Caliente", fees_units=1, result_status="ganó")
    loss = row(subscriber_id="other", result_status=0, profit_loss=0, event_id="another")
    report = ledger.build_subscriber_ledger_reports("current", [proof, loss])
    assert report["ledger_status"] == ledger.READY
    first, second = report["ledger_rows"]
    assert first["selection"] == "first team" and first["sportsbook"] == "caliente"
    assert first["date"] == "2026-10-01" and first["odds_taken"] == 2.5
    assert first["profit_loss"] == 14 and first["profit_basis"] == "derived_after_explicit_fees"
    assert second["result"] == "loss" and second["profit_loss"] == 0
    assert report["global_summary"]["roi"] == .7
    assert ledger.result_status("-1") == "loss"


@pytest.mark.parametrize("bad", [
    row(stake_units=None, recommended_stake=60), row(decimal_price=None),
    row(stake_units=0, recommended_stake=20), row(profit_units=float("inf")),
    row(profit_units="nan"), row(profit=9, profit_loss=0), row(grade="lost"),
    row(stake_units=True), row(stake_units=-1),
])
def test_incomplete_or_conflicting_receipt_cannot_inflate_performance(bad):
    report = ledger.build_subscriber_ledger_reports("current", [bad, row(event_id="other")])
    assert report["ledger_status"] != ledger.READY
    assert report["global_summary"]["roi"] is None
    assert report["subscriber_summaries"][0]["roi"] is None
    assert report["sport_performance"][0]["roi"] is None
    json.dumps(report, allow_nan=False)


def test_csv_nan_is_not_an_absent_receipt_and_duplicate_columns_are_rejected():
    text = "\ufeffsubscriber_id,event_id,stake,odds,result,profit_loss\ns,e,10,2,win,NaN"
    report = ledger.build_subscriber_ledger_reports_from_text("current", text)
    assert report["ledger_status"] == ledger.BLOCKED
    assert report["global_summary"]["roi"] is None
    dup = ledger.build_subscriber_ledger_reports_from_text("current", "subscriber_id,subscriber_id,event,result\na,b,x,win")
    assert dup["ledger_status"] == ledger.BLOCKED and dup["ledger_rows"] == []


def test_personal_view_recomputes_every_aggregate_and_export():
    rows = [row(ledger_id="local", sport="tennis"), row(ledger_id="other", result_status="push"),
            row(subscriber_id="second", ledger_id="local", sport="other sport", result_status="loss")]
    report = ledger.build_subscriber_ledger_reports("current", rows)
    assert report["ledger_status"] == ledger.READY
    assert report["unique_event_count"] == 1 and report["ledger_row_count"] == 3
    selected = ledger.select_subscriber_ledger(report, "first")
    assert selected["ledger_row_count"] == 2 and selected["global_summary"]["win_rate_ex_push_cancel"] == 1
    assert selected["global_summary"]["roi"] == .75
    assert "other sport" not in ledger.export_subscriber_ledger_json(selected)
    assert {r["subscriber_id"] for r in csv.DictReader(io.StringIO(ledger.export_ledger_rows_csv(selected)))} == {"first"}
    assert ledger.select_subscriber_ledger(report, "missing")["ledger_status"] == ledger.BLOCKED
    assert report["subscriber_count"] == 2


def test_mixed_workspaces_missing_identity_and_duplicate_rows_do_not_enter_totals():
    rows = [row(workspace_id="foreign"), row(subscriber_id="", name="team"), row(test_window_id="foreign"),
            row(ledger_id="dup"), row(ledger_id="dup", result_status="loss"), row(ledger_id="ok")]
    report = ledger.build_subscriber_ledger_reports("current", rows)
    assert report["ledger_status"] == ledger.BLOCKED
    assert [r["ledger_id"] for r in report["ledger_rows"]] == ["ok"]
    assert report["global_summary"]["profit_loss"] == 15
    assert "foreign" not in ledger.export_subscriber_ledger_json(report)


def test_missing_events_and_pending_rows_do_not_create_fake_performance():
    pending = row(event_id="", result_status="pending", sport="tennis")
    report = ledger.build_subscriber_ledger_reports("current", [pending, row(sport="hockey", result_status="loss")])
    summary = report["global_summary"]
    assert summary["unique_event_count"] == 1
    assert summary["best_sport"] == summary["worst_sport"] == "hockey"
    assert summary["roi"] == -1 and report["ledger_rows"][0]["profit_loss"] is None


def test_csv_neutralizes_text_formulas_and_keeps_numeric_losses():
    report = ledger.build_subscriber_ledger_reports("current", [row(selection="=SUM(A1)", result_status="loss")])
    exported = next(csv.DictReader(io.StringIO(ledger.export_ledger_rows_csv(report))))
    assert exported["selection"] == "'=SUM(A1)" and float(exported["profit_loss"]) == -10


@pytest.mark.parametrize("language", ["English", "Español"])
def test_page_filters_saved_source_and_invalidates_stale_inputs(monkeypatch, language):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(commercial_platform_tools, "load_persistent_ledger",
                        lambda **kw: pd.DataFrame([row(test_window_id="current"),
                                                  row(test_window_id="foreign", subscriber_id="private"),
                                                  row(subscriber_id="orphan")]))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"))
    app.session_state["aba_subscriber_workspace"] = "current"
    app.session_state["aba_global_language"] = language
    app.run(timeout=30).switch_page("pages/subscriber_ledger.py").run(timeout=30)
    assert not app.exception
    app.button(key="subscriber_ledger_run").click().run(timeout=30)
    assert not app.exception
    assert app.session_state["subscriber_ledger_report"]["subscriber_count"] == 1
    data = ledger.csv_from_rows([row(), row(subscriber_id="second")])
    app.text_area(key="subscriber_ledger_csv").set_value(data).run()
    assert "subscriber_ledger_report" not in app.session_state
    app.button(key="subscriber_ledger_run").click().run()
    app.selectbox(key="subscriber_ledger_scope").select("second").run()
    assert not app.exception
    assert app.metric and all("first" not in e.value for e in app.json)
    app.text_input(key="subscriber_ledger_workspace_id").set_value("new").run()
    assert "subscriber_ledger_report" not in app.session_state
    assert not app.text_area(key="subscriber_ledger_csv").value
    assert not app.exception


def test_download_reimport_keeps_derived_profit_separate_from_explicit_receipts():
    data = [row(ledger_id="with_fee", fees_units=2), row(ledger_id="before_fee"),
            row(ledger_id="reported", result_status="loss", profit_units=0)]
    initial = ledger.build_subscriber_ledger_reports("same", data)
    exported = ledger.export_ledger_rows_csv(initial)
    restored = ledger.build_subscriber_ledger_reports_from_text("same", exported)
    assert restored["ledger_hash"] == initial["ledger_hash"]
    assert restored["global_summary"]["profit_loss"] == 28
    assert ledger.build_subscriber_ledger_reports_from_text("other", exported)["ledger_status"] == ledger.BLOCKED


def test_duplicate_proof_grades_and_ambiguous_subscriber_identity_are_not_counted():
    rows = [row(proof_id="same"), row(proof_id="same", result_status="loss"),
            row(subscriber_id="first", client_id="second")]
    report = ledger.build_subscriber_ledger_reports("current", rows)
    assert report["ledger_status"] == ledger.BLOCKED
    assert report["ledger_row_count"] == 0


def test_csv_backed_receipts_have_clear_return_basis_and_symmetric_odds():
    raw = "subscriber_id,event_id,stake,american_odds,grade\nA,e,100,-120,1\nB,e,100,+120,1"
    report = ledger.build_subscriber_ledger_reports_from_text("current", raw)
    assert report["global_summary"]["profit_loss"] == pytest.approx(203.333333)
    assert report["global_summary"]["unique_event_count"] == 1
    assert report["global_summary"]["roi_basis"] == "includes_estimates_before_unspecified_fees"


def test_summary_rows_without_settlements_have_no_profit_or_rankings():
    report = ledger.build_subscriber_ledger_reports("current", [row(result_status="pending")])
    assert report["global_summary"]["profit_loss"] is None
    assert report["global_summary"]["best_sport"] is None
    assert report["global_summary"]["roi_basis"] == "unavailable"


def test_results_template_is_private_and_does_not_record_a_suggestion_as_a_receipt():
    from datetime import datetime, timedelta, timezone

    from autonomous_betting_agent import subscriber_intelligence as signals

    profiles = [dict(subscriber_id=person, bankroll=100, name=person, sportsbooks="caliente")
                for person in ("first", "second")]
    now = datetime.now(timezone.utc).replace(microsecond=0)
    market = dict(event="A vs B", event_id="e1", sport="tennis", sportsbook="caliente", market_type="moneyline",
                  selection="A", decimal_odds=2.1, model_probability=.66, risk_level="LOW",
                  price_timestamp=now.isoformat(), event_start_utc=(now + timedelta(hours=1)).isoformat(),
                  source_mode="manual_verified", verification_method="manual", manual_attestation=True,
                  sports_analysis_supported=True, final_action="PLAYABLE VALUE")
    report = signals.build_subscriber_intelligence("current", profiles, market_rows=[
        market, {**market, "event_id": "e2", "sportsbook": "unauthorized"}])
    template = ledger.results_worksheet(report, "current", "first")
    assert "second" not in template and "unauthorized" not in template
    [entry] = list(csv.DictReader(io.StringIO(template)))
    assert entry["subscriber_id"] == "first" and entry["event_id"] == "e1"
    assert entry["result"] == "pending" and not any(entry[k] for k in ("stake", "odds_taken", "profit_loss"))
    assert ledger.results_worksheet(report, "other", "first") == ""
    assert ledger.results_worksheet(report, "current", "missing") == ""
    report["personalized_rows"][0]["subscriber_id"] = "second"
    assert ledger.results_worksheet(report, "current", "first") == ""
