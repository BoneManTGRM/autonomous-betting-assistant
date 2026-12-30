from copy import deepcopy
import re
from autonomous_betting_agent.prediction_report_archive import read_predictions, selected_team, price
from autonomous_betting_agent.frozen_prediction_magazine import magazine_row, magazine_pages, render_magazine_predictions
from autonomous_betting_agent.report_display_contract import display_decision
from autonomous_betting_agent.magazine_second_page_patch import generate_parlay_candidates, PARLAY_PLAYABLE


def test_all_frozen_rows_keep_forecast_and_do_not_promote_price():
    games = read_predictions()
    before = deepcopy(games)
    for game in games:
        row = magazine_row(game)
        assert row["selected_pick"] == selected_team(game)["name"]
        assert row.get("american_odds") == price(game)
        assert row["report_provider_calls_allowed"] is False
        assert "model_probability" not in row
        assert "expected_value_per_unit" not in row
        assert "price_timestamp" not in row and "source_observed_at" not in row
        assert not display_decision(row)["report_display_actionable"]
        candidates, diag = generate_parlay_candidates(row)
        assert diag["eligible_legs"] == 0
        assert not any(c.status == PARLAY_PLAYABLE for c in candidates)
    assert before == games


def test_magazine_renderer_paired_pages_offline(monkeypatch):
    import socket
    def reject(*a, **kw):
        raise AssertionError("unexpected network")
    monkeypatch.setattr(socket.socket, "connect", reject)
    monkeypatch.setattr(socket, "create_connection", reject)
    rows = read_predictions()
    for game in (rows[0], next(g for g in rows if g["league"]=="NBA" and not g["market"])):
        for lang in ("en", "es"):
            pages = magazine_pages(game, lang)
            assert len(pages) >= 2
            assert pages[0].size == (1080,1620)
            assert not pages[0].info.get("report_display_actionable",False)
            for page in pages: page.close()
    pdf = render_magazine_predictions((rows[0],))
    assert pdf.startswith(b"%PDF")
    assert len(re.findall(rb"/Type /Page\b",pdf))>=2
