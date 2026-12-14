"""Limits apply to recorded receipts. Viewing a suggestion never records one."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import subscriber_export_center as exports
from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_ledger as ledger
from autonomous_betting_agent.market_optimizer_preview import build_market_optimizer_preview
from autonomous_betting_agent.subscriber_exposure import LEDGERS, event_day

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = "aba_limits"
TOMORROW = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)


def offer(identity="next", **fields):
    return {"event_id": identity, "event": "East vs West", "sport": "tennis", "sportsbook": "Book",
            "market_type": "moneyline", "selection": "East", "decimal_odds": 2.1, "model_probability": 0.62,
            "sports_analysis_supported": True, "price_timestamp": datetime.now(timezone.utc).isoformat(),
            "event_start_utc": TOMORROW.isoformat(), "source_mode": "manual_verified",
            "verification_method": "manual", "manual_attestation": True, **fields}


def profile(sid="one", **fields):
    return signals.normalize_profile({"subscriber_id": sid, "bankroll": 100, "sportsbooks": "Book",
                                      "max_daily_bets": 2, "max_stake_per_bet": 2, **fields})


def receipt(**fields):
    return {"subscriber_id": "one", "ledger_id": "previous", "event_id": "prior", "date": TOMORROW.isoformat(),
            "sportsbook": "Book", "stake": 35, "odds_taken": 2.1, "result": "pending", **fields}


def history(*rows):
    return ledger.build_subscriber_ledger_reports(WORKSPACE, rows)


def build(snapshot, offers=None, profiles=None):
    return signals.build_subscriber_intelligence(WORKSPACE, profiles or [profile()],
                                                 market_rows=offers or [offer()], ledger_report=snapshot)


def test_pending_exposure_and_daily_limits_are_per_person_and_do_not_mutate_the_ledger():
    snapshot = history(receipt())
    before = deepcopy(snapshot)
    offers = [offer("PRIOR", decimal_odds=2.3), offer(), offer("third", decimal_odds=2)]
    result = build(snapshot, offers, [profile(), profile("two")])
    first, second = result["subscriber_reports"]
    assert result["exposure_ledger_hash"] == snapshot["ledger_hash"]
    assert first["bet_count"] == 1 and second["bet_count"] == 2
    assert first["recommendations"][0]["event_id"] == "next"
    assert {r["filter_reason"] for r in first["recommendations"][1:]} == {
        "event already in ledger", "max daily bet limit"}
    assert all(r["recommended_stake"] == 0 for r in first["recommendations"][1:])
    stats = first["exposure"]
    assert stats["available_before_preview"] == 65
    assert stats["pending_stake"] == 35 and stats["available_after_preview"] == 63
    assert stats["event_days"] == [{"event_day": event_day(TOMORROW.isoformat()),
                                    "recorded": 1, "in_preview": 1, "remaining": 0}]
    assert second["exposure"]["pending_stake"] == 0
    assert snapshot == before
    assert build(snapshot, offers, [profile(), profile("two")])["subscriber_hash"] == result["subscriber_hash"]


@pytest.mark.parametrize("result,count", [("win", 0), ("loss", 0), ("push", 0), ("cancel", 1), ("pending", 0)])
def test_limit_counts_recorded_picks_except_cancellations(result, count):
    [r] = build(history(receipt(result=result)), profiles=[profile(max_daily_bets=1)])["subscriber_reports"]
    assert r["bet_count"] == count
    assert r["exposure"]["pending_stake"] == (35 if result == "pending" else 0)


def test_date_only_is_local_offset_is_respected_and_pending_stakes_span_days():
    assert event_day("2026-12-19T05:59:59Z") == event_day("2026-12-18") == "2026-12-18"
    assert event_day("2026-12-19T06:00:00Z") == "2026-12-19"
    assert not event_day("2026-12-19T05:59:59")
    for result, count in [("pending", 0), ("loss", 1)]:
        snapshot = history(receipt(date="2020-01-01", stake=99, result=result))
        [r] = build(snapshot)["subscriber_reports"]
        assert r["bet_count"] == count
        assert r["exposure"]["event_days"][0]["recorded"] == 0
        if not count:
            assert r["recommendations"][0]["filter_reason"] == "subscriber bankroll exhausted"


@pytest.mark.parametrize("change", [{"stake": None}, {"result": "unknown"}, {"date": "unsure"},
                                    {"event_id": ""}, {"subscriber_id": "ONE"}])
def test_incomplete_ledger_blocks_matching_recipient_only(change):
    first, other = build(history(receipt(**change)), profiles=[profile(), profile("other")])["subscriber_reports"]
    assert first["exposure"]["review_reason"] and first["exposure"]["available_after_preview"] is None
    assert first["bet_count"] == 0 and first["recommendations"][0]["recommended_stake"] == 0
    assert other["bet_count"] == 1


def test_ledger_wrong_workspace_tampering_empty_and_rejected_cannot_create_recommendations():
    real = history(receipt())
    for invalid in ({}, history(receipt(), receipt()), {**real, "ledger_status": ledger.BLOCKED},
                    ledger.build_subscriber_ledger_reports("other", [receipt()]), {**real, "ledger_rows": []},
                    {**real, "ledger_rows": [{**real["ledger_rows"][0], "stake": 1}]}):
        result = build(invalid)
        assert result["subscriber_status"] == signals.BLOCKED and result["personalized_rows"] == []


def test_exports_require_the_bound_snapshot_even_when_ledger_is_hidden_and_recheck_limits():
    original, changed = history(receipt()), history(receipt(stake=99))
    unbound = build(None)
    result = build(original)
    hidden = exports.build_subscriber_export_center(WORKSPACE, result, original, current_ledger=original,
                                                    include_history=False)
    assert hidden["export_status"] != exports.BLOCKED and hidden["export_packages"][0]["bet_count"] == 1
    assert hidden["export_packages"][0]["ledger_rows"] == []
    for source, supplied, active in [(result, None, None), (result, changed, None), (result, original, changed),
                                     (result, changed, original), (unbound, None, original), (unbound, changed, None)]:
        blocked = exports.build_subscriber_export_center(WORKSPACE, source, supplied, current_ledger=active,
                                                         include_history=False)
        assert blocked["export_status"] == exports.BLOCKED and not blocked["export_packages"]
    # A matching recalculated checksum by itself does not enforce the actual rules.
    result["exposure_ledger_hash"] = changed["ledger_hash"]
    payload = {k: v for k, v in result.items() if k not in ("subscriber_hash", "generated_at_utc")}
    result["subscriber_hash"] = signals.stable_hash("subscriber_hash", payload, 32)
    blocked = exports.build_subscriber_export_center(WORKSPACE, result, changed, current_ledger=changed)
    assert blocked["export_status"] == exports.BLOCKED


def test_session_receipt_to_preview_to_settlement_and_backup():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=40)
    state = app.session_state
    state["aba_subscriber_workspace"] = WORKSPACE
    state["aba_subscriber_profiles"] = {WORKSPACE: [profile()]}
    state["market_optimizer_preview_report"] = build_market_optimizer_preview(WORKSPACE, [offer()])
    app.run().switch_page("pages/subscriber_intelligence.py").run()
    app.button(key="subscriber_intelligence_run").click().run()
    assert not app.exception and state["subscriber_intelligence_report"]["subscriber_reports"][0]["bet_count"] == 1
    app.switch_page("pages/subscriber_ledger.py").run()
    assert not app.exception
    next(w for w in app.text_input if w.label == "Sportsbook on receipt").set_value("Book")
    for w in app.number_input:
        w.set_value({"Recorded stake": 3.0, "Decimal odds taken": 2.2}[w.label])
    next(w for w in app.button if w.label == "Save pending receipt").click().run()
    assert not app.exception and not app.error
    assert state[LEDGERS][WORKSPACE]["global_summary"]["pending"] == 1
    assert "subscriber_intelligence_report" not in state
    app.switch_page("pages/subscriber_intelligence.py").run()
    assert not app.exception
    assert any(w.label == "Download private backup" for w in app.get("download_button"))
    app.button(key="subscriber_intelligence_run").click().run()
    first = state["subscriber_intelligence_report"]["subscriber_reports"][0]
    assert first["bet_count"] == 0 and first["exposure"]["pending_stake"] == 3
    app.switch_page("pages/subscriber_ledger.py").run()
    next(w for w in app.radio if w.label == "Outcome").set_value("loss")
    next(w for w in app.button if w.label == "Save result").click().run()
    assert not app.exception and not app.error
    assert state[LEDGERS][WORKSPACE]["global_summary"]["profit_loss"] == -3
    saved = deepcopy(state[LEDGERS][WORKSPACE])
    app.text_area(key="subscriber_ledger_csv").set_value(ledger.csv_from_rows([receipt()])).run()
    app.button(key="subscriber_ledger_run").click().run()
    assert not app.exception and state[LEDGERS][WORKSPACE] == saved
    next(w for w in app.button if w.label.startswith("Replace the history")).click().run()
    assert state[LEDGERS][WORKSPACE]["global_summary"]["pending"] == 1
    app.text_input(key="subscriber_ledger_workspace_id").set_value("other").run()
    assert not app.exception and "subscriber_ledger_report" not in state
    assert not app.metric


def test_logout_clears_private_workspace_state_including_captured_maps(monkeypatch):
    monkeypatch.setenv("ABA_REQUIRE_LOGIN", "true")
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=30)
    state = app.session_state
    state["aba_local_access_session"] = {"name": "admin", "role": "admin", "active": True}
    state["aba_subscriber_profiles"] = profiles = {WORKSPACE: [profile()]}
    state[LEDGERS] = ledgers = {WORKSPACE: history(receipt())}
    state["subscriber_intelligence_report"] = build(None)
    app.run().switch_page("pages/subscriber_ledger.py").run()
    app.button(key="aba_local_logout").click().run()
    assert not app.exception and not profiles and not ledgers
    assert not any(k in state for k in (LEDGERS, "subscriber_intelligence_report", "aba_subscriber_profiles"))


def test_admin_totals_preserve_small_receipts_and_case_insensitive_event_counts():
    snapshot = history(receipt(result="loss", stake=0.0000001),
                       receipt(subscriber_id="two", event_id="PRIOR", result="loss", stake=0.0000001))
    result = build(snapshot, profiles=[profile(), profile("two")])
    export = exports.build_subscriber_export_center(WORKSPACE, result, snapshot)
    admin = export["admin_dashboard_summary"]
    assert admin["total_unique_events"] == 1
    assert admin["total_stake"] == 0.0000002 and admin["portfolio_roi"] == -1
