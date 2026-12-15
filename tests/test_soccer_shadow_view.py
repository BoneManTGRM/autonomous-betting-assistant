"""Exercise the tracker with in-memory uploads and controlled model responses."""
import sys
from types import ModuleType

import pytest

from autonomous_betting_agent.soccer_shadow_view import PREFIX
from tests.test_prospective_evidence_page import page, no_external_or_historical_calls


@pytest.fixture
def backend(monkeypatch):
    api = ModuleType("autonomous_betting_agent.soccer_packets")
    monkeypatch.setitem(sys.modules, api.__name__, api)
    return api


def tracker(language):
    app = page(language)
    app.radio(key="aba_prospective_v1_mode").set_value("soccer").run()
    assert not app.exception
    return app


@pytest.mark.parametrize("lang", ["en", "es"])
def test_create_and_expire_download(backend, lang):
    fields = dict(home="West City", away="East Club", league="TEST", bookmaker="Example",
                  kickoff="2030-01-02T12:00:00Z", observed_at="2030-01-01T12:00:00+00:00")
    prices = {"H": 1.8, "D": 3.4, "A": 4.2}

    def create(files, **kwargs):
        assert files == [b"first", b"second"]
        assert kwargs == dict(fields, prices=prices)
        return dict(model=dict(H=.01, D=.29, A=.70), market=dict(H=.5, D=.3, A=.2),
                    history_games=110, captured_at="2030-01-01T12:01:00Z", packet_sha256="a"*64)

    backend.create_packet = create
    app = tracker(lang)
    assert all(i.value is None for i in app.number_input)
    assert all(not i.value for i in app.text_input)
    app.file_uploader(key=PREFIX+"history").set_value([("a.csv", b"first", "text/csv"),
                                                       ("b.csv", b"second", "text/csv")])
    for key, val in fields.items():
        app.text_input(key=PREFIX+key).set_value(val)
    for side, price in prices.items():
        app.number_input(key=PREFIX+side).set_value(price)
    app.button(key=PREFIX+"create").click().run()
    assert not app.exception and not app.error
    assert len(app.get("download_button")) == 1
    assert app.dataframe[0].value.iloc[0, 1] == "1.00%"
    app.text_input(key=PREFIX+"home").set_value("New").run()
    assert not app.get("download_button") and not app.dataframe and not app.table
    app.radio(key="aba_prospective_v1_mode").set_value("legacy").run()
    assert not app.exception and not app.file_uploader and not app.get("download_button")
    app.radio(key="aba_prospective_v1_mode").set_value("soccer").run()
    assert not app.text_input(key=PREFIX+"home").value


@pytest.mark.parametrize("lang", ["en", "es"])
def test_review_preserves_coverage_and_never_shows_unscored_metrics(backend, lang):
    def review(files, results):
        assert files == [b"one", b"two"]
        if results == b"bad":
            raise ValueError("private detail")
        scored = int(results == b"good")
        val = .41 if scored else None
        return dict(submitted=2, unique_events=2, pending=2-scored, duplicates=0, excluded=0, scored=scored,
                    model_brier=val, model_log_loss=val, market_brier=val, market_log_loss=val,
                    rows=[dict(event="A vs B", status="scored" if scored else "pending", actual="D" if scored else None),
                          dict(event="C vs D", status="pending", actual=None)])
    backend.review_packets = review
    app = tracker(lang)
    app.radio(key=PREFIX+"stage").set_value("results").run()
    app.file_uploader(key=PREFIX+"prior").set_value([("a.json", b"one", "application/json"),
                                                     ("b.json", b"two", "application/json")])
    for payload in (b"good", b"pending", b"bad"):
        app.file_uploader(key=PREFIX+"results").set_value(("scores.csv", payload, "text/csv"))
        app.button(key=PREFIX+"compare").click().run()
        assert not app.exception
        if payload == b"good":
            assert "50.0%" in app.metric[0].value and len(app.dataframe) == 2
            assert app.dataframe[1].value.iloc[0, 2] == ("Empate" if lang == "es" else "Draw")
            assert len(app.get("download_button")) == 1
        elif payload == b"pending":
            assert "0.0%" in app.metric[0].value and len(app.dataframe) == 1
        else:
            assert app.error and "private detail" not in app.error[0].value
            assert not app.get("download_button") and not app.dataframe and not app.table


def test_downloaded_packet_roundtrips_through_real_backend(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import json
    import streamlit as st
    from autonomous_betting_agent import soccer_packets

    clock = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(soccer_packets, "_now", lambda _: clock)
    download = st.download_button
    payloads = []

    def capture(label, data, **kwargs):
        payloads.append(data)
        return download(label, data, **kwargs)

    app = tracker("en")
    monkeypatch.setattr(st, "download_button", capture)
    header = "Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR\n"
    games = "".join(f"T,{clock-timedelta(days=i):%d/%m/%Y},12:00,East,West,2,1,H\n" for i in range(10, 70))
    app.file_uploader(key=PREFIX+"history").upload("past.csv", (header + games).encode(), "text/csv")
    for name, value in dict(home="East", away="West", league="T", bookmaker="Test",
                            observed_at=clock.isoformat(), kickoff="2026-01-03T13:00Z").items():
        app.text_input(key=PREFIX+name).set_value(value)
    for key, value in {"H": 1.8, "D": 3.4, "A": 4.2}.items():
        app.number_input(key=PREFIX+key).set_value(value)
    app.button(key=PREFIX+"create").click().run()
    assert not app.exception and not app.error
    packet = json.loads(payloads[0])
    assert packet["history_games"] == 60 and packet["promotion_allowed"] is False
    clock += timedelta(days=2)
    app.radio(key=PREFIX+"stage").set_value("results").run()
    assert not app.get("download_button")
    app.file_uploader(key=PREFIX+"prior").upload("packet.json", payloads[0].encode(), "application/json")
    scores = header + "T,03/01/2026,13:00,East,West,1,1,D\n"
    app.file_uploader(key=PREFIX+"results").upload("scores.csv", scores.encode(), "text/csv")
    app.button(key=PREFIX+"compare").click().run()
    assert not app.exception and not app.error
    review = json.loads(payloads[1])
    assert review["scored"] == 1 and review["rows"][0]["actual"] == "D"
    assert review["model_brier"] == pytest.approx(sum((p - (s == "D")) ** 2 for s, p in packet["model"].items()))


@pytest.mark.parametrize("lang", ["en", "es"])
def test_historical_comparison_is_separate_from_pregame_receipts(lang):
    app = tracker(lang)
    app.radio(key=PREFIX+"stage").set_value("archive").run()
    assert not app.exception and not app.text_input
    app.button(key=PREFIX+"replay").click().run()
    assert app.error and not app.get("download_button")
    header = "Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,B365H,B365D,B365A\n"
    earlier = "".join(f"T,01/09/2024,A{i},B{i},1,1,D,,,\n" for i in range(50))
    later = "T,01/10/2024,A0,B1,0,1,A,2,3,4\n"
    for key, games in [("earlier", earlier), ("later", later)]:
        app.file_uploader(key=PREFIX+key).upload(key+".csv", (header+games).encode(), "text/csv")
    app.button(key=PREFIX+"replay").click().run()
    assert not app.exception and not app.error and app.metric[0].value == "1 / 1"
    metrics = app.table[0].value
    assert list(metrics.columns) == (["Métrica", "Modelo", "Mercado"] if lang == "es" else ["Metric", "Model", "Market"])
    assert metrics.shape == (4, 3) and metrics.iloc[3, 0] == "ECE"
    assert metrics.iloc[0, 2] == "0 (0.0%)" and len(app.get("download_button")) == 1
    app.radio(key=PREFIX+"stage").set_value("pregame").run()
    assert not app.get("download_button") and not app.dataframe and not app.table
