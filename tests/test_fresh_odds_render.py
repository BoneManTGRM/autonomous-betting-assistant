"""Guard against Streamlit magic rendering widget return objects on the slate."""
from pathlib import Path

from streamlit.testing.v1 import AppTest
import pytest


@pytest.mark.parametrize("language", ["en", "es"])
def test_slate_shows_tables_and_empty_states_without_widget_documentation(monkeypatch, language):
    from autonomous_betting_agent import sidebar_nav

    monkeypatch.setattr(sidebar_nav, "render_app_sidebar", lambda *args, **kwargs: language)
    page = Path(__file__).resolve().parents[1] / "pages" / "fresh_odds_slate_builder.py"
    app = AppTest.from_file(str(page)).run(timeout=15)
    assert not app.exception
    assert len(app.info) == 2 and not app.dataframe
    assert not app.get("help"), "Widget API documentation leaked into the odds page"
    if language == "es":
        assert app.multiselect[0].options == ["Ganador", "Hándicap", "Total del partido"]

    # Simulate a paid-provider response without invoking any external service.
    from autonomous_betting_agent import fresh_odds_slate_builder as builder

    event = dict(id="synthetic", home_team="North", away_team="South", sport_key="basketball_nba",
                 sport_title="Test", commence_time="2099-02-01T15:00Z", bookmakers=[
                     dict(key="example", title="Example", markets=[
                         dict(key="h2h", outcomes=[dict(name="North", price=1.85), dict(name="South", price=2.1)])])])
    monkeypatch.setenv("ODDS_API_KEY", "synthetic-test-only")
    monkeypatch.setattr(builder, "fetch_the_odds_api_payload", lambda *a, **k: [event])
    app.toggle[0].set_value(True).run()
    app.button[-1].click().run()
    assert not app.exception and not app.error and app.success
    assert len(app.dataframe) >= 2 and len(app.dataframe[1].value) == 2
    assert not app.get("help")
