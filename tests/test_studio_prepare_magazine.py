"""A large magazine only renders on demand, and only for the selected inputs."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import app_feed_delivery, report_feed_service


def test_magazine_preparation_and_invalidation(monkeypatch, tmp_path):
    monkeypatch.setattr(app_feed_delivery, "FEED_ROOT", tmp_path / "legacy")
    monkeypatch.setattr(report_feed_service, "FEED_ROOT", tmp_path / "feed")
    root = Path(__file__).resolve().parents[1]
    rows = [
        dict(event=f"Fixture {i} vs Guest {i}", prediction=f"Fixture {i}", sport="Baseball",
             decimal_price=2.1, model_probability=0.58, workspace_id="test_01",
             event_id=f"fixture-{i}", market_type="moneyline", bookmaker="Fixture Book")
        for i in range(7)
    ]
    app = AppTest.from_file(str(root / "streamlit_app.py"), default_timeout=90).run()
    key = "report_studio_prepared_magazine_pdf"
    app.session_state["odds_lock_pro_locked_rows"] = rows[:6]
    app.switch_page("pages/report_studio.py").run()
    assert not app.exception and key not in app.session_state
    prep = [button for button in app.button if button.label == "Prepare magazine PDF"]
    assert len(prep) == 2
    prep[0].click().run()
    assert not app.exception
    assert app.session_state[key]["pdf"].startswith(b"%PDF")
    assert len([item for item in app.get("download_button") if item.proto.label == "Download Magazine PDF"]) == 2
    app.session_state["odds_lock_pro_locked_rows"] = rows[1:]
    app.run()
    assert not app.exception and key not in app.session_state
    app.session_state["odds_lock_pro_locked_rows"] = rows[:1]
    app.run()
    assert not app.exception and app.session_state[key]["pdf"].startswith(b"%PDF")
