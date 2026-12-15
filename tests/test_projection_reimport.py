"""Research comparisons cannot turn into provider quotes by changing import paths."""
from datetime import datetime, timezone
import json
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent.fresh_odds_slate_builder import build_slate_rows_from_payload
from autonomous_betting_agent.live_odds import summarize_event
from autonomous_betting_agent.odds_api import odds_api_payload_to_rows
from autonomous_betting_agent.odds_import import read_odds_json


def event(**metadata):
    book = dict(key="test", title="Test", last_update="2099-01-01T12:00:00Z", markets=[
        dict(key="h2h", outcomes=[dict(name="Home", price=1.9), dict(name="Away", price=2.02)])])
    return dict(id="a", sport_key="basketball_nba", sport_title="NBA", home_team="Home", away_team="Away",
                commence_time="2099-01-02T12:00:00Z", bookmakers=[book]) | metadata


@pytest.mark.parametrize("marker", [
    dict(research_only=True), dict(actionable=False), dict(source="aba_odds_v1"),
    dict(format="aba-odds-v1"), dict(schema="aba-odds-v1"),
    dict(research_only="True"), dict(actionable="false"),
])
def test_research_markers_block_before_normalization(marker):
    now = datetime(2099, 1, 1, 12, tzinfo=timezone.utc)
    flagged = event(**marker)
    assert summarize_event(event(), now=now) is not None
    assert summarize_event(flagged, now=now) is None
    assert summarize_event(flagged) is None
    assert odds_api_payload_to_rows([event(), flagged]) == []
    for data in ([flagged], [event(), flagged], {"data": [flagged]}, {"data": [event()], **marker}):
        assert build_slate_rows_from_payload("The Odds API", data) == []
        assert build_slate_rows_from_payload("SportsDataIO", data) == []
    with pytest.raises(ValueError, match="invalid_odds_json"):
        read_odds_json(json.dumps([flagged]).encode())


@pytest.mark.parametrize("level", ["book", "market", "outcome"])
def test_embedded_research_flag_cannot_be_split_off(level):
    fixture = event()
    book = fixture["bookmakers"][0]
    market = book["markets"][0]
    record = {"book": book, "market": market, "outcome": market["outcomes"][0]}[level]
    record["actionable"] = False
    assert summarize_event(fixture) is None
    assert odds_api_payload_to_rows([fixture]) == []
    assert build_slate_rows_from_payload("The Odds API", [fixture]) == []


@pytest.mark.parametrize("language,wrapped", [("en", False), ("es", True)])
def test_projection_upload_warns_without_reusing_previous_slate(monkeypatch, language, wrapped):
    from autonomous_betting_agent import sidebar_nav, pick_hold_store

    save = Mock()
    monkeypatch.setattr(sidebar_nav, "render_app_sidebar", lambda *a, **kw: language)
    monkeypatch.setattr(pick_hold_store, "save_held_rows", save)
    app = AppTest.from_file("../pages/fresh_odds_slate_builder.py").run(timeout=15)

    def upload(payload):
        field = next(f for f in app.file_uploader if f.key.startswith("fosb_upload_"))
        field.upload("event.json", json.dumps(payload).encode(), "application/json")
        app.run()
        assert not app.exception and not app.error

    upload([event()])
    assert len(app.session_state["fresh_odds_slate_builder_rows"]) == 2 and app.dataframe
    projection = event(research_only=True, actionable=False, source="aba_odds_v1")
    upload(dict(schema="aba-odds-v1", events=[projection]) if wrapped else [projection])
    warning = "solo para investigación" if language == "es" else "research only"
    assert any(warning in w.value.lower() for w in app.warning)
    assert not app.dataframe and "fresh_odds_slate_builder_rows" not in app.session_state
    assert "ara_latest_predictions" not in app.session_state
    save.assert_not_called()

    upload([event(id="new")])
    assert {row["event_id"] for row in app.session_state["fresh_odds_slate_builder_rows"]} == {"new"}
    assert app.dataframe and not app.warning
    save.assert_not_called()
