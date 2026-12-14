"""Actual operator controls for session-only receipt entry and settlement."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_ledger as ledger


FORM = """
import streamlit as st
from autonomous_betting_agent.subscriber_entry import render_entry
state = st.session_state
state["submitted"] = render_entry(st, "alpha", state["lang"], state["preview"], state["active"])
"""


def _app(active=None, lang="en", with_preview=True, now=None):
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    profiles = [signals.normalize_profile(dict(subscriber_id="one", bankroll=100, sportsbooks="book"))]
    offer = dict(event="A vs B", event_id="E1", sport="tennis", sportsbook="book", market_type="moneyline",
                 selection="A", decimal_odds=2.1, model_probability=.66, risk_level="LOW",
                 price_timestamp=now.isoformat(), event_start_utc=(now + timedelta(hours=1)).isoformat(),
                 source_mode="manual_verified", verification_method="manual", manual_attestation=True,
                 sports_analysis_supported=True)
    app = AppTest.from_string(FORM, default_timeout=30)
    app.session_state["lang"] = lang
    app.session_state["active"] = active
    app.session_state["aba_subscriber_profiles"] = {"alpha": profiles}
    app.session_state["preview"] = signals.build_subscriber_intelligence(
        "alpha", profiles, market_rows=[offer], ledger_report=active) if with_preview else {}
    return app.run()


def _pending(**fields):
    return dict({"subscriber_id": "two", "ledger_id": "L2", "event_id": "e1", "date": "2026-09-02",
                 "odds_taken": 2.3, "sportsbook": "book", "stake": 10, "result": "pending"}, **fields)


@pytest.mark.parametrize("lang", ["en", "es"])
def test_record_then_settle_actual_receipt_preserves_other_recipient(lang):
    active = ledger.build_subscriber_ledger_reports("alpha", [_pending(result="win")])
    before = deepcopy(active)
    app = _app(active, lang)
    assert not app.exception and app.session_state["submitted"] is None
    assert all(field.value is None for field in app.number_input)
    assert app.text_input[0].value == ""
    app.button[0].click().run()
    assert app.error and app.session_state["submitted"] is None
    app.text_input[0].set_value("Book")
    app.number_input[0].set_value(2.5)
    app.number_input[1].set_value(4.0)
    app.button[0].click().run()
    assert not app.exception and not app.error
    pending = app.session_state["submitted"]
    original, receipt = pending["ledger_rows"]
    assert active == before and original == active["ledger_rows"][0]
    assert receipt["subscriber_id"] == "one" and receipt["result"] == "pending"
    assert receipt["profit_loss"] is None and receipt["stake"] == 4 and receipt["odds_taken"] == 2.5
    assert receipt["source_recommendation_id"] == receipt["ledger_id"]
    app.session_state["active"] = pending
    app.run()
    assert not app.text_input and app.radio[-1].value is None
    app.button[0].click().run()
    assert app.error and app.session_state["submitted"] is None
    app.radio[-1].set_value("win")
    app.number_input[0].set_value(0.5)
    app.button[0].click().run()
    assert not app.exception and not app.error
    settled = app.session_state["submitted"]
    assert settled["ledger_rows"][0] == original and receipt["result"] == "pending"
    final = settled["ledger_rows"][1]
    assert final["profit_loss"] == 5.5 and final["profit_basis"] == "derived_after_explicit_fees"
    assert final["ledger_id"] == receipt["ledger_id"] and final["result"] == "win"
    app.session_state["active"] = settled
    app.run()
    assert not app.button and app.session_state["submitted"] is None


def test_stale_or_cross_workspace_or_changed_profile_never_records():
    app = _app()
    assert app.button
    original = deepcopy(app.session_state["aba_subscriber_profiles"])
    app.session_state["aba_subscriber_profiles"]["alpha"][0]["enabled"] = False
    app.run()
    assert not app.button
    app.session_state["aba_subscriber_profiles"] = original
    app.session_state["active"] = ledger.build_subscriber_ledger_reports("alpha", [_pending(result="win")])
    app.run()
    assert not app.button
    app.session_state["active"] = ledger.build_subscriber_ledger_reports("beta", [_pending()])
    app.run()
    assert app.error and not app.button and not app.exception


def test_cancellation_releases_event_but_never_the_same_receipt_id():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    cancelled = _pending(subscriber_id="one", result="cancel")
    app = _app(ledger.build_subscriber_ledger_reports("alpha", [cancelled]), now=now)
    assert not app.exception and app.button
    rid = app.session_state["preview"]["personalized_rows"][0]["recommendation_id"]
    retry = _app(ledger.build_subscriber_ledger_reports("alpha", [dict(cancelled, ledger_id=rid)]), now=now)
    assert not retry.exception and not retry.button


def test_mixed_day_receipts_display_mexico_city_date():
    receipt = _pending(date="2026-12-25T03:00:00Z")
    app = _app(ledger.build_subscriber_ledger_reports("alpha", [receipt]), with_preview=False)
    assert "2026-12-24 CDMX" in app.selectbox[0].options[0]


def test_incomplete_receipt_cannot_be_settled_in_form():
    app = _app(ledger.build_subscriber_ledger_reports("alpha", [_pending(sportsbook="")]), with_preview=False)
    assert not app.exception and not app.button


def test_existing_fees_retained_and_no_switching_between_receipts():
    active = ledger.build_subscriber_ledger_reports("alpha", [_pending(fees_units=1.5), _pending(ledger_id="L3")])
    app = _app(active)
    app.radio[0].set_value("settle").run()
    assert not app.exception and not app.number_input
    app.radio[-1].set_value("loss")
    app.button[0].click().run()
    saved = app.session_state["submitted"]
    assert saved["ledger_rows"][0]["profit_loss"] == -11.5
    assert saved["ledger_rows"][1] == active["ledger_rows"][1]
