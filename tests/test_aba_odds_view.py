"""Offline, session-scoped odds comparisons. No provider, forwarding or persistence."""
import json
import sys
from types import ModuleType
from unittest.mock import Mock

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent.aba_odds_view import LIMIT, PREFIX, PREVIEW, _tables


def comparison():
    prices = [1.925, 2.0]
    clock = dict(observed_at="2026-05-17T00:14:00Z", expires_at="2026-05-17T00:29:00Z")
    market = dict(key="totals", line=3.5, timing="recent", book_count=2,
                  outcomes=[dict(name=name, point=3.5, best_price=price, best_book="Beta" if i else "Alpha",
                                 market_probability=.51 if i == 0 else .49, **clock)
                            for i, (name, price) in enumerate(zip(["Over", "Under"], prices))],
                  books=[dict(key="a", title="Alpha", prices=[1.925, 1.90], **clock),
                         dict(key="b", title="Beta", prices=[1.89, 2.0], **clock)])
    event = dict(id="one", sport_key="soccer", sport_title="Cup", commence_time="2026-05-17T01:00:00Z",
                 home_team="East", away_team="West", markets=[market])
    return dict(schema="aba-odds-v1", as_of_utc="2026-05-17T00:15:00Z", source="quotes_csv",
                research_only=True, actionable=False, events=[event], exclusions={"expired": 2, "conflict": 1})


@pytest.fixture
def backend(monkeypatch):
    api = ModuleType("autonomous_betting_agent.aba_odds")
    api.compare_odds = Mock(return_value=comparison())
    api.export_csv = Mock(return_value=b"research_csv")
    template = ModuleType("autonomous_betting_agent.odds_import")
    template.CSV_HEADER = "event_id,market,selection\n"
    for module in (api, template):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    return api


def desk(language):
    app = AppTest.from_string(
        "from autonomous_betting_agent.aba_odds_view import render_odds_desk\n"
        f"render_odds_desk('{language}')"
    ).run(timeout=15)
    assert not app.exception
    return app


@pytest.mark.parametrize("language", ["en", "es-MX"])
def test_compare_only_on_click_and_clear_on_edits(backend, language, monkeypatch):
    es = language == "es-MX"
    outputs = {}
    original = st.download_button

    def capture(label, data, **kwargs):
        outputs[kwargs["mime"]] = data
        return original(label, data, **kwargs)

    monkeypatch.setattr(st, "download_button", capture)
    app = desk(language)
    assert outputs["text/csv"].startswith("event_id,")
    assert app.radio[0].value == "quotes_csv"
    app.radio[1].set_value("paste").run()
    app.text_area[0].set_value("data").run()
    backend.compare_odds.assert_not_called()
    app.button[0].click().run()
    assert not app.exception and not app.error
    backend.compare_odds.assert_called_once_with(b"data", "quotes_csv")
    backend.export_csv.assert_called_once_with(backend.compare_odds.return_value)
    assert outputs["text/csv"] == b"research_csv"
    assert json.loads(outputs["application/json"]) == backend.compare_odds.return_value
    assert any(("NO APOSTAR" if es else "NO BET") in m.value for m in app.markdown)
    assert any(("Momio vencido" if es else "Expired quote") + " (2)" in item.value for item in app.caption)
    best, raw = [element.value for element in app.dataframe]
    assert list(best.iloc[0, :5]) == ["East – West", "Más de 3.5" if es else "Over 3.5", "1.925", "51.00%", "Alpha"]
    assert len(raw) == 4 and "1.89" in raw.values
    for table in (best, raw):
        assert "2026-05-17T00:14:00Z" in table.values and "2026-05-17T00:29:00Z" in table.values
    app.text_area[0].set_value("changed").run()
    assert not app.dataframe and len(app.get("download_button")) == 1  # Blank template remains.
    backend.compare_odds.assert_called_once()
    backend.compare_odds.side_effect = ValueError("private raw input")
    app.button[0].click().run()
    assert app.error and "private raw input" not in app.error[0].value and not app.dataframe
    assert len(app.get("download_button")) == 1


@pytest.mark.parametrize("source,extension", [("quotes_csv", "csv"), ("football_data", "csv"), ("odds_json", "json")])
def test_upload_and_session_isolation(backend, source, extension):
    app = desk("es")
    app.session_state["fresh_odds_slate_builder_rows"] = ["unrelated"]
    app.radio[0].set_value(source).run()
    app.button[0].click().run()
    assert app.error
    upload = ("test." + extension, b"prices", "application/json" if extension == "json" else "text/csv")
    app.file_uploader[0].set_value(upload).run()
    backend.compare_odds.assert_not_called()
    app.button[0].click().run()
    assert app.dataframe and not app.exception
    backend.compare_odds.assert_called_once_with(b"prices", source)
    app.session_state["aba_test_window_id"] = "test_02"
    app.run()
    assert not app.file_uploader[0].value and not app.dataframe and len(app.get("download_button")) == 1
    assert not any(k.startswith(PREFIX + "test_01_") for k in app.session_state.keys())
    assert app.session_state["fresh_odds_slate_builder_rows"] == ["unrelated"]
    app.session_state["aba_test_window_id"] = "test_01"
    app.run()
    assert not app.file_uploader[0].value and not app.dataframe
    backend.compare_odds.assert_called_once()


def test_source_switch_clears_results_and_empty_comparison_explains_skips(backend):
    app = desk("en")
    app.file_uploader[0].upload("a.csv", b"first", "text/csv")
    app.button[0].click().run()
    assert app.dataframe
    app.radio[0].set_value("odds_json").run()
    assert not app.dataframe and not app.get("download_button") and not app.file_uploader[0].value
    backend.compare_odds.return_value.update(events=[], exclusions={"incomplete": 3})
    app.file_uploader[0].upload("b.json", b"[]", "application/json")
    app.button[0].click().run()
    assert app.info and not app.dataframe and not app.get("download_button")
    assert any("Incomplete market (3)" in item.value for item in app.caption)
    app.radio[0].set_value("quotes_csv").run()
    assert not app.file_uploader[0].value


def test_unknown_times_and_historical_prices_and_bounded_preview():
    event = comparison()["events"][0]
    market = event["markets"][0]
    for item in market["books"] + market["outcomes"]:
        item.update(observed_at=None, expires_at=None)
    for timing, label in [("undated", "Undated"), ("historical", "Historical")]:
        market["timing"] = timing
        best, raw = _tables([event] * (PREVIEW + 1), lambda en, mx: en)
        for table in (best, raw):
            assert len(table) == PREVIEW
            assert table[-1]["Timing"] == label
            assert table[0]["Observed"] == table[0]["Expires"] == "—"


def test_paste_size_bound_uses_bytes_before_parsing(backend):
    app = desk("en")
    app.radio[1].set_value("paste").run()
    app.text_area[0].set_value("á" * (LIMIT // 2 + 1))
    app.button[0].click().run()
    assert app.error and not app.dataframe and len(app.get("download_button")) == 1
    backend.compare_odds.assert_not_called()


@pytest.mark.parametrize("language", ["en", "es-MX"])
def test_manual_comparison_roundtrips_both_books_through_real_engine(monkeypatch, language):
    from datetime import datetime, timezone
    from autonomous_betting_agent import aba_odds

    compare = aba_odds.compare_odds
    reports = []

    def capture(data, source):
        assert source == "quotes_csv"
        report = compare(data, source, now=datetime(2026, 5, 17, 10, tzinfo=timezone.utc))
        reports.append(report)
        return report

    monkeypatch.setattr(aba_odds, "compare_odds", capture)
    app = desk(language)
    app.radio[1].set_value("entry").run()
    assert len(app.button) == 1 and not app.file_uploader and not app.text_area
    assert app.selectbox[0].value == "soccer"
    app.checkbox[0].check().run()
    assert len(app.datetime_input) == 3 and all(field.value is None for field in app.datetime_input)
    assert len(app.number_input) == 6 and all(field.value is None for field in app.number_input)
    app.datetime_input[0].set_value(datetime(2026, 5, 17, 12))
    for field, value in zip(app.text_input, ["Copa, Norte", "Águilas", "South", "Alpha", "Beta"], strict=True):
        field.set_value(value)
    for field, price in zip(app.number_input, [1.9, 3.6, 4.0, 2.0, 3.3, 4.1], strict=True):
        field.set_value(price)
    app.run()
    assert not reports
    app.button[0].click().run()
    assert not app.exception and not app.error and len(app.dataframe) == 2
    event = reports[0]["events"][0]
    assert event["home_team"] == "Águilas" and event["sport_title"] == "Copa, Norte"
    assert event["commence_time"] == "2026-05-17T12:00:00+00:00"
    market = event["markets"][0]
    assert market["book_count"] == 2 and market["timing"] == "undated"
    assert all(row["observed_at"] is None and row["expires_at"] is None for row in market["outcomes"])
    assert {o["name"]: o["best_price"] for o in market["outcomes"]} == {"Águilas": 2.0, "South": 4.1, "Draw": 3.6}
    app.datetime_input[1].set_value(datetime(2026, 5, 17, 9, 56)).run()
    assert not app.dataframe and len(app.get("download_button")) == 1
    app.button[0].click().run()
    market = reports[1]["events"][0]["markets"][0]
    assert market["book_count"] == 1 and market["timing"] == "recent"
    assert market["books"][0]["observed_at"] == "2026-05-17T09:56:00+00:00"
    assert reports[1]["exclusions"] == {"undated_ignored": 1}
    app.text_input[-1].set_value("ALPHA")
    app.button[0].click().run()
    assert app.error and not app.dataframe and len(reports) == 2
    app.selectbox[0].set_value("tennis").run()
    assert len(app.number_input) == 2 and not any(field.value for field in app.text_input)
    app.button[0].click().run()
    assert app.error and len(reports) == 2
    app.datetime_input[0].set_value(datetime(2026, 5, 17, 12, 30))
    for field, value in zip(app.text_input, ["Open", "A", "B", "Alpha"], strict=True):
        field.set_value(value)
    for field, price in zip(app.number_input, [1.85, 2.04], strict=True):
        field.set_value(price)
    app.button[0].click().run()
    assert not app.error and not app.exception
    market = reports[2]["events"][0]["markets"][0]
    assert market["book_count"] == 1 and market["timing"] == "undated"
    assert {o["name"]: o["best_price"] for o in market["outcomes"]} == {"A": 1.85, "B": 2.04}
    app.radio[1].set_value("upload").run()
    assert not app.dataframe and not app.datetime_input
    app.radio[1].set_value("entry").run()
    assert all(field.value is None for field in app.datetime_input)
    assert not any(field.value for field in app.text_input)


def test_paid_provider_off_by_default_and_secrets_never_echoed(monkeypatch):
    from autonomous_betting_agent import fresh_odds_slate_builder as builder
    from autonomous_betting_agent import sidebar_nav

    fetch = Mock(side_effect=RuntimeError("sensitive-request-parameters"))
    monkeypatch.setattr(builder, "fetch_the_odds_api_payload", fetch)
    monkeypatch.setattr(sidebar_nav, "render_app_sidebar", lambda *args, **kwargs: "en")
    monkeypatch.setenv("ODDS_API_KEY", "synthetic-test-only")
    app = AppTest.from_file("../pages/fresh_odds_slate_builder.py").run(timeout=15)
    assert not app.exception
    provider_button = next(b for b in app.button if b.label == "Fetch odds for selected sport")
    assert provider_button.disabled
    from streamlit.testing.v1.errors import AppTestError
    with pytest.raises(AppTestError, match="disabled"):
        provider_button.click()
    fetch.assert_not_called()
    app.selectbox(key="fosb_sport_preset").set_value("EPL Soccer").run()
    next(t for t in app.toggle if "The Odds API" in t.label).set_value(True).run()
    fetch.assert_not_called()
    next(b for b in app.button if b.label == "Fetch odds for selected sport").click().run()
    fetch.assert_called_once()
    assert fetch.call_args.kwargs["sport_key"] == "soccer_epl"
    assert fetch.call_args.kwargs["regions"] == "us,uk,eu"
    assert not app.exception and app.error
    assert "sensitive-request-parameters" not in app.error[0].value


def test_research_csv_cannot_be_sent_as_a_pro_predictor_file(monkeypatch):
    from autonomous_betting_agent import pick_hold_store, sidebar_nav
    from autonomous_betting_agent.aba_odds import compare_odds, export_csv

    save = Mock()
    monkeypatch.setattr(pick_hold_store, "save_held_rows", save)
    monkeypatch.setattr(sidebar_nav, "render_app_sidebar", lambda *args, **kwargs: "en")
    result = compare_odds(b"Div,Date,Time,HomeTeam,AwayTeam,B365H,B365D,B365A\n"
                          b"E0,01/01/2099,17:00,North,South,2,3,4\n", "football_data")
    app = AppTest.from_file("../pages/fresh_odds_slate_builder.py").run(timeout=15)
    uploader = next(f for f in app.file_uploader if f.label == "Upload Pro Predictor CSV")
    uploader.upload("aba_odds.csv", export_csv(result), "text/csv")
    app.run()
    assert not app.exception and any("Market Optimizer" in w.value for w in app.warning)
    assert "ara_latest_predictions" not in app.session_state
    save.assert_not_called()
