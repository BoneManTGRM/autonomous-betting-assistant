"""Offline Streamlit regressions for the optimizer → subscriber handoff."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent.market_optimizer_preview import csv_from_rows

ROOT = Path(__file__).resolve().parents[1]
REPORT = "market_optimizer_preview_report"
DOWNSTREAM = ("subscriber_intelligence_report", "subscriber_export_center_report")
MARKET = "market_optimizer_market_csv"
HISTORY = "market_optimizer_history_csv"
WORKSPACE = "market_optimizer_workspace_id"
RUN = "market_optimizer_run"


def synthetic_row(**overrides):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    row = dict(
        event_id="test-event", event="Home vs Away", sport="tennis",
        sportsbook="Test Book", market_type="moneyline", selection="Home", line="",
        decimal_odds="2.1", model_probability="0.61", event_start_utc=(now + timedelta(days=1)).isoformat(),
        price_timestamp=(now - timedelta(minutes=2)).isoformat(), source_mode="manual_verified",
        verification_method="manual", manual_attestation="true", sports_analysis_supported="true",
    )
    return {**row, **overrides}


def optimizer(**state):
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=40)
    for key, val in state.items():
        app.session_state[key] = val
    app.run().switch_page("pages/market_optimizer.py").run()
    assert not app.exception
    return app


def put(app, text=None):
    if text is not None:
        app.text_area(key=MARKET).set_value(text)
    app.button(key=RUN).click().run()
    assert not app.exception


def seed_downloads(app):
    for key in DOWNSTREAM:
        app.session_state[key] = {"workspace_id": "test_01", "preview_only": True}


def assert_cleared(app):
    assert not app.exception
    assert all(k not in app.session_state for k in (REPORT, *DOWNSTREAM))


@pytest.mark.parametrize("spanish", [False, True])
def test_manual_to_subscriber_snapshot_and_invalidations(spanish):
    app = optimizer()
    if spanish:
        app.radio(key="aba_radio_market_optimizer_language").set_value("Español").run()
        assert "Optimizador" in app.title[0].value
    app.text_input(key=WORKSPACE).set_value("alpha").run()
    seed_downloads(app)
    put(app, "\ufeff" + csv_from_rows([synthetic_row()]))
    report = app.session_state[REPORT]
    assert report["workspace_id"] == app.session_state["aba_subscriber_workspace"] == "alpha"
    assert report["market_row_count"] == report["playable_count"] == 1
    assert report["preview_only"] and report["files_written"] == report["live_changes"] == 0
    assert all(k not in app.session_state for k in DOWNSTREAM)
    assert any("subscriber_intelligence" in link.proto.page for link in app.main.get("page_link"))
    seed_downloads(app)
    app.number_input(key="market_optimizer_bankroll").set_value(300.0).run()
    assert_cleared(app)
    put(app)
    assert REPORT in app.session_state
    seed_downloads(app)
    app.text_input(key=WORKSPACE).set_value("beta").run()
    assert_cleared(app)
    assert not app.text_area(key=MARKET).value
    assert not app.text_area(key=HISTORY).value


@pytest.mark.parametrize("invalid", [
    "event_id,selection,market_type,selection\ne,home,moneyline,away",
    'event_id,market_type,selection\n"bad,fixture,home',
    "event_id,market_type,selection\ne,moneyline,home,surplus",
    "event_id,market_type,selection\ne,moneyline",
    "event_id,market_type,selection\n",
    "unrelated,data\n1,2",
    "event_id,market_type,selection,workspace_id\ne,moneyline,home,beta",
])
def test_invalid_manual_market_cannot_publish_or_leave_old_result(invalid):
    app = optimizer()
    put(app, csv_from_rows([synthetic_row()]))
    seed_downloads(app)
    put(app, invalid)
    assert_cleared(app)
    assert app.error


def test_reject_mixed_workspace_history_and_clear_downstream():
    app = optimizer()
    put(app, csv_from_rows([synthetic_row()]))
    seed_downloads(app)
    app.text_area(key=HISTORY).set_value("workspace_id,sport,result\ntest_01,tennis,win\nbeta,tennis,loss")
    put(app)
    assert_cleared(app)
    assert app.error


def test_session_handoff_needs_bound_source_and_tracks_changes():
    app = optimizer(
        pro_predictor_latest_rows=[synthetic_row()],
        pro_predictor_latest_workspace_id="test_01",
        odds_lock_pro_candidate_rows=[synthetic_row(workspace_id="other", event_id="private")],
        odds_lock_pro_locked_rows=[dict(workspace_id="other", sport="tennis", result="win")],
    )
    put(app)
    report = app.session_state[REPORT]
    assert report["market_hunter_rows"][0]["event_id"] == "test-event"
    assert report["history_row_count"] == 0
    assert app.session_state["market_optimizer_source_key"] == "pro_predictor_latest_rows"
    seed_downloads(app)
    app.session_state["pro_predictor_latest_rows"] = [synthetic_row(event_id="second")]
    app.run()
    assert_cleared(app)
    put(app)
    assert app.session_state[REPORT]["market_hunter_rows"][0]["event_id"] == "second"
    app.session_state["pro_predictor_latest_workspace_id"] = "beta"
    app.run()
    assert_cleared(app)
    put(app)
    assert REPORT not in app.session_state


def test_manual_preview_with_expired_quote_must_be_rerun():
    app = optimizer()
    put(app, csv_from_rows([synthetic_row()]))
    seed_downloads(app)
    app.session_state[REPORT]["market_hunter_rows"][0]["expires_at_utc"] = "2000-01-01T00:00:00Z"
    app.run()
    assert_cleared(app)
    assert app.warning


def test_upload_and_invalid_encoding_clears_previous_downloads():
    app = optimizer()
    app.selectbox(key="market_optimizer_market_source").select("upload").run()
    app.file_uploader[0].set_value(("test.csv", csv_from_rows([synthetic_row()]).encode(), "text/csv"))
    put(app)
    assert app.session_state[REPORT]["playable_count"] == 1
    seed_downloads(app)
    app.file_uploader[0].set_value(("bad.csv", b"\xff", "text/csv")).run()
    assert_cleared(app)
    assert app.error


def test_verified_preview_survives_navigation_with_same_source():
    app = optimizer()
    app.text_input(key=WORKSPACE).set_value("alpha").run()
    text = csv_from_rows([synthetic_row()])
    put(app, text)
    digest = app.session_state[REPORT]["optimizer_hash"]
    app.switch_page("pages/subscriber_intelligence.py").run()
    assert not app.exception
    assert app.text_input(key="subscriber_intelligence_workspace_id").value == "alpha"
    assert app.radio(key="sub_mode_alpha").value == "auto"
    assert not any("market_optimizer" in link.proto.page for link in app.main.get("page_link"))
    app.switch_page("pages/market_optimizer.py").run()
    assert not app.exception
    assert app.text_area(key=MARKET).value == text
    assert app.session_state[REPORT]["optimizer_hash"] == digest
    app.radio(key="aba_radio_market_optimizer_language").set_value("Español").run()
    assert not app.exception
    assert app.session_state[REPORT]["optimizer_hash"] == digest


def test_market_only_predictor_row_is_diagnostic_only():
    # No provider update time or independent model confirmation is inferred
    # from the predictor's saved time, market consensus or ranking.
    app = optimizer(
        pro_predictor_latest_workspace_id="test_01",
        pro_predictor_latest_rows=[{
            "event_id": "fixture", "event": "Home vs Away", "sport": "tennis", "bookmaker": "Test book",
            "market_type": "h2h", "prediction": "Home", "decimal_price": 2.1, "model_probability": 0.65,
            "sports_analysis_supported": False, "event_start_utc": synthetic_row()["event_start_utc"],
        }],
    )
    put(app)
    row = app.session_state[REPORT]["market_hunter_rows"][0]
    assert row["selection"] == "Home" and row["decimal_odds"] == 2.1
    assert row["final_action"] == "NO BET" and row["suggested_stake_units"] == 0


def test_unmarked_slate_cannot_borrow_old_scan_workspace():
    app = optimizer(
        pro_predictor_latest_workspace_id="test_01",
        pro_predictor_latest_rows=[synthetic_row(slate_builder_source="pro_predictor_csv_import")],
    )
    put(app)
    assert REPORT not in app.session_state


def test_upload_roundtrip_and_workspace_switch():
    app = optimizer()
    app.selectbox(key="market_optimizer_market_source").select("upload").run()
    data = csv_from_rows([synthetic_row()])
    app.file_uploader[0].set_value(("test.csv", data.encode(), "text/csv"))
    put(app)
    digest = app.session_state[REPORT]["optimizer_hash"]
    app.switch_page("pages/subscriber_intelligence.py").run()
    app.switch_page("pages/market_optimizer.py").run()
    assert not app.exception
    assert app.session_state[REPORT]["optimizer_hash"] == digest
    app.text_input(key=WORKSPACE).set_value("beta").run()
    assert_cleared(app)
    assert not app.text_area(key=MARKET).value


def test_scoped_history_is_opt_in_and_recognizes_proof_results():
    proof = dict(test_window_id="test_01", sport="tennis", bookmaker="Test Book",
                 market_type="moneyline", result_status="loss", profit_units="-1")
    app = optimizer(odds_lock_pro_locked_rows=[dict(proof, event_id=str(i)) for i in range(5)])
    put(app, csv_from_rows([synthetic_row()]))
    assert app.session_state[REPORT]["history_row_count"] == 0
    app.selectbox(key="market_optimizer_history_source").select("odds_lock_pro_locked_rows")
    put(app)
    assert app.session_state[REPORT]["history_row_count"] == 5
    row = app.session_state[REPORT]["market_hunter_rows"][0]
    assert row["segment_sample_size"] == 5
    assert row["final_action"] == "NO BET"


@pytest.mark.parametrize("spanish", [False, True])
def test_manual_price_form_requires_attestations_and_compares_books(spanish):
    from zoneinfo import ZoneInfo
    app = optimizer()
    if spanish:
        app.radio(key="aba_radio_market_optimizer_language").set_value("Español").run()
    prefix = "quote_test_01_"
    def add():
        next(b for b in app.button if b.label in ("Agregar cuota", "Add price")).click().run()
        assert not app.exception

    assert app.datetime_input(key=prefix + "observed").value is None
    assert app.datetime_input(key=prefix + "start").value is None
    zone = "America/Mexico_City" if spanish else "UTC"
    app.radio(key=prefix + "zone").set_value(zone)
    now = datetime.now(ZoneInfo(zone)).replace(tzinfo=None, second=0, microsecond=0)
    row = synthetic_row()
    for key in ("event_id", "event", "sport", "selection", "sportsbook"):
        app.text_input(key=prefix + key).set_value(row[key])
    app.number_input(key=prefix + "percent").set_value(61.0)
    app.number_input(key=prefix + "decimal_odds").set_value(2.1)
    app.datetime_input(key=prefix + "start").set_value(now + timedelta(hours=1))
    app.datetime_input(key=prefix + "observed").set_value(now - timedelta(minutes=19))
    app.checkbox(key=prefix + "attest").check()
    add()
    assert app.error and not app.text_area(key=MARKET).value
    app.checkbox(key=prefix + "support").check()
    add()
    assert app.error and not app.text_area(key=MARKET).value
    app.datetime_input(key=prefix + "observed").set_value(now)
    add()
    assert app.success
    assert not app.checkbox(key=prefix + "attest").value
    assert not app.checkbox(key=prefix + "support").value
    assert app.datetime_input(key=prefix + "observed").value is None
    app.text_input(key=prefix + "sportsbook").set_value("Second book")
    app.number_input(key=prefix + "decimal_odds").set_value(2.2)
    app.datetime_input(key=prefix + "observed").set_value(now)
    app.checkbox(key=prefix + "attest").check()
    app.checkbox(key=prefix + "support").check()
    add()
    assert app.success
    put(app)
    result = app.session_state[REPORT]
    assert result["playable_count"] == 2
    assert result["best_book_rows"][0]["best_sportsbook"] == "Second book"


def test_optimizer_click_rechecks_prices(monkeypatch):
    import json
    import streamlit as st
    from autonomous_betting_agent import market_optimizer_preview

    downloads = {}
    original = st.download_button
    def capture(label, data, *args, **kwargs):
        downloads[label] = data
        return original(label, data, *args, **kwargs)

    monkeypatch.setattr(st, "download_button", capture)
    app = optimizer()
    put(app, csv_from_rows([synthetic_row()]))
    assert json.loads(downloads["Optimizer JSON"]())["playable_count"] == 1

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(minutes=16)

    monkeypatch.setattr(market_optimizer_preview, "datetime", Later)
    assert json.loads(downloads["Optimizer JSON"]())["playable_count"] == 0
    assert "NO BET" in downloads["All markets CSV"]()
    assert not json.loads(downloads["Pro view JSON"]())["best_plays"]
