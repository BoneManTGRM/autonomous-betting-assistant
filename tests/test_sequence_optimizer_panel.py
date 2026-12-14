"""Bilingual Streamlit exercise using two independent, manually checked fixture prices."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent.market_optimizer_preview import csv_from_rows


@pytest.mark.parametrize("spanish", [False, True])
def test_manual_sequential_review_separated_from_parlay_and_invalidated(spanish):
    now = datetime.now(timezone.utc)
    rows = [
        dict(event_id=f"event-{i}", event=f"East{i} vs West{i}", sport="tennis",
             sportsbook="Fixture Book", market_type="moneyline", selection=f"East{i}",
             decimal_odds="2.1", model_probability="0.61",
             event_start_utc=(now + timedelta(days=i)).isoformat(),
             price_timestamp=(now - timedelta(minutes=1)).isoformat(),
             source_mode="manual_verified", verification_method="manual",
             manual_attestation="true", sports_analysis_supported="true")
        for i in (2, 1)
    ]
    path = Path(__file__).resolve().parents[1] / "streamlit_app.py"
    app = AppTest.from_file(str(path), default_timeout=40)
    app.run().switch_page("pages/market_optimizer.py").run()
    if spanish:
        app.radio(key="aba_radio_market_optimizer_language").set_value("Español").run()
    app.text_area(key="market_optimizer_market_csv").set_value(csv_from_rows(rows))
    app.button(key="market_optimizer_run").click().run()
    assert not app.exception
    assert app.session_state["market_optimizer_preview_report"]["playable_count"] == 2
    assert any(e.label == ("Análisis de cadena secuencial" if spanish else "Sequential chain analysis")
               for e in app.expander)
    select = next(m for m in app.multiselect if m.key.startswith("sequence_"))
    select.set_value([1, 0]).run()
    assert not app.exception

    def current():
        return "\n".join(t.value for t in app.text)

    def field(suffix):
        return next(widget for widget in app.text_input
                    if widget.key.startswith("sequence_") and widget.key.endswith(suffix))

    assert ("SIN APUESTA" if spanish else "NO BET") in current()
    assert ("Dependencia sin validar" if spanish else "Dependence unresolved") in current()
    field("_end").set_value((now + timedelta(hours=30)).isoformat())
    field("_basis").set_value("Independent fixture").run()
    assert not app.exception
    report = current()
    assert ("SOLO INVESTIGACIÓN" if spanish else "RESEARCH") in report
    assert report.index("1. East1") < report.index("2. East2")
    assert "37.2%" in report and "62.8%" in report
    assert "+0.452 u" in report and "+0.562 u" in report
    assert ("Ganador" if spanish else "Moneyline") in report
    assert "PLAYABLE" not in report
    field("_end").set_value((now + timedelta(days=3)).isoformat()).run()
    assert ("Eventos traslapados" if spanish else "Overlapping events") in current()
    assert "37.2%" not in current()
    app.text_input(key="market_optimizer_workspace_id").set_value("another").run()
    assert "East1" not in current() and "market_optimizer_preview_report" not in app.session_state
