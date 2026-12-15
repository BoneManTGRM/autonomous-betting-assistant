"""One sequential research view shared by the optimizer and its downloads."""
import csv
from datetime import datetime, timedelta, timezone
from html import unescape
from io import StringIO
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import chain_analysis as engine
from autonomous_betting_agent.market_optimizer_preview import csv_from_rows


NOW = datetime(2026, 9, 8, 18, tzinfo=timezone.utc)


def quote(i, now=NOW, **changes):
    return dict({
        "event": f"East{i} vs West{i}", "event_id": f"evt{i}", "sport": "tennis",
        "market_type": "moneyline", "selection": f"East{i}", "model_probability": .6,
        "decimal_odds": 2.0, "source_mode": "manual_verified", "verification_method": "manual",
        "sports_analysis_supported": True, "manual_attestation": True, "sportsbook": "Example Book",
        "price_timestamp": now.isoformat(), "event_start_utc": (now + timedelta(days=i)).isoformat(),
    }, **changes)


def scenario():
    return [quote(i, expected_settlement_utc=(NOW + timedelta(days=i, hours=6)).isoformat(),
                  probability_lower=.55, probability_upper=.65,
                  independence_scenario=True, independence_basis="private analysis")
            for i in range(1, 4)]


@pytest.mark.parametrize("language", ["en", "es-MX"])
def test_report_keeps_every_step_and_all_numbers_consistent(language):
    rows = scenario()
    rows[0].update(event="East1 <script>private</script> & café", private_key="hidden")
    rows[-1]["model_probability"] = .56
    text, html, sheet = (engine.chain_scenario_export(reversed(rows), language, fmt, now=NOW)
                         for fmt in ("txt", "html", "csv"))
    assert "<script>" not in html
    assert html.count("<article>") == 3 and "break-inside:avoid" in html
    for line in text.splitlines()[2:]:
        assert line in unescape(html)
    data = list(csv.reader(StringIO(sheet)))
    assert len(data) == 4
    for index, (summary, step, detail, timing, analysis) in enumerate(data[1:], 1):
        assert int(step) == index
        assert f"East{index}" in detail
        assert f"{detail}\n{timing}\n{analysis}" in text
        assert summary in text
        assert rows[index-1]["expected_settlement_utc"] in timing
    for view in (text, html, sheet):
        assert "hidden" not in view and "private analysis" not in view
        assert "20.2%" in view and "79.8%" in view and "16.6%–27.5%" in view
        assert "2026-09-08T18:15:00+00:00" in view and "36.0%" in view
        assert "PLAYABLE" not in view
        if language.startswith("es"):
            assert "Paso más débil 3" in view and "Supervivencia acumulada" in view
            assert "Manual price" not in view and "unverified" not in view
        else:
            assert "Weakest step 3" in view and "Cumulative survival" in view


@pytest.mark.parametrize(("change", "reason"), [
    ({"decision_at_utc": (NOW + timedelta(seconds=1)).isoformat()}, "invalid_chronology"),
    ({"decision_at_utc": (NOW - timedelta(seconds=1)).isoformat()}, "invalid_chronology"),
    ({"prediction_timestamp": NOW.isoformat(), "predicted_at_utc": (NOW + timedelta(hours=1)).isoformat()},
     "refresh_required"),
    ({"expected_settlement_utc": NOW.isoformat()}, "invalid_settlement_window"),
    ({"expected_settlement_utc": "2026-09-14T18:00:00"}, "invalid_settlement_window"),
    ({"independence_basis": "unknown"}, "unknown_dependence"),
])
def test_inconsistent_unsettled_steps_do_not_publish_math(change, reason):
    rows = scenario()
    rows[-1].update(change)
    report = engine.analyze_chain(rows, now=NOW)
    assert reason in report["reasons"]
    for fmt in ("txt", "csv", "html"):
        view = engine.chain_scenario_export(rows, "en", fmt, now=NOW)
        assert "NO BET" in view and "Chain EV" not in view and "Cumulative survival" not in view


def test_scenario_input_cannot_unlock_a_decision():
    review = engine.analyze_chain(scenario(), now=NOW)
    assert review["status"] == "RESEARCH" and not review["actionable"]
    assert review["steps"][1]["model"] == "assumed"
    assert not any(s["review_current"] for s in review["steps"])


@pytest.mark.parametrize("es", [False, True])
def test_deferred_download_matches_view_rechecks_expiry_and_resets_scenario(monkeypatch, es):
    downloads = {}
    original = st.download_button

    def capture(label, data, *args, **kwargs):
        if label.startswith(("Chain · ", "Cadena · ")):
            downloads[label.split()[-1]] = data
        return original(label, data, *args, **kwargs)

    monkeypatch.setattr(st, "download_button", capture)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"), default_timeout=40)
    app.run().switch_page("pages/market_optimizer.py").run()
    if es:
        app.radio(key="aba_radio_market_optimizer_language").set_value("Español").run()
    clock = datetime.now(timezone.utc)
    app.text_area(key="market_optimizer_market_csv").set_value(csv_from_rows([quote(i, clock) for i in (1, 2, 3)]))
    app.button(key="market_optimizer_run").click().run()
    next(m for m in app.multiselect if m.key.startswith("sequence_")).set_value([0, 1]).run()
    assert not app.exception
    end = (clock + timedelta(hours=30)).isoformat()
    next(f for f in app.text_input if f.key.endswith("_end")).set_value(end)
    next(f for f in app.text_input if f.key.endswith("_basis")).set_value("private note").run()
    assert not app.exception
    assert downloads["TXT"]() in [w.value for w in app.text]
    for download in downloads.values():
        contents = download()
        assert "36.0%" in contents and "private note" not in contents and "East3" not in contents
        assert ("supuesto del usuario" if es else "unverified user assumption") in contents
    assert set(downloads) == {"TXT", "HTML", "CSV"}
    previous = dict(downloads)
    downloads.clear()
    app.button(key="market_optimizer_run").click().run()
    assert not app.exception and not downloads
    assert not next(m for m in app.multiselect if m.key.startswith("sequence_")).value

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return (clock + timedelta(minutes=15)).astimezone(tz)

    monkeypatch.setattr(engine, "datetime", Later)
    for download in previous.values():
        expired = download()
        assert ("Momio vencido" if es else "Price expired") in expired
        assert "36.0%" not in expired and "Example Book" not in expired


def test_source_bounds_and_dependencies_survive_optimizer_scoring():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"), default_timeout=40)
    app.run().switch_page("pages/market_optimizer.py").run()
    clock = datetime.now(timezone.utc)
    rows = [quote(i, clock, probability_lower=.55, probability_upper=.65, independence_confirmed=True,
                  independence_basis="imported claim", expected_settlement_utc=(clock+timedelta(days=i, hours=4)).isoformat())
            for i in (1, 2)]
    for flagged in (False, True):
        rows[1]["correlation_warning"] = "weather dependency" if flagged else ""
        app.text_area(key="market_optimizer_market_csv").set_value(csv_from_rows(rows))
        app.button(key="market_optimizer_run").click().run()
        select = next(m for m in app.multiselect if m.key.startswith("sequence_"))
        select.set_value([0, 1]).run()
        assert not app.exception and "Dependence unresolved" in app.text[-1].value
        next(f for f in app.text_input if f.key.endswith("_basis")).set_value("Assumption for testing").run()
        assert not app.exception
        body = app.text[-1].value
        assert "imported claim" not in body and "weather dependency" not in body
        assert ("30.3%–42.3%" in body) is not flagged
        assert ("Dependence unresolved" in body) is flagged
