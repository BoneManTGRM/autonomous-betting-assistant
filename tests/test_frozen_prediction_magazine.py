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


def test_frozen_bilingual_source_evidence_and_historical_rows():
    from autonomous_betting_agent.active_magazine_export_guard import public_truth_pairs, _source_diagnostics
    from autonomous_betting_agent.frozen_prediction_magazine import MLB_HISTORICAL_AUDIT, historical_audit_row, historical_audit_pages
    for game in read_predictions():
        en = magazine_row(game, "en")
        es = magazine_row(game, "es")
        for field in ("selected_pick", "event_start_utc", "frozen_prediction_timestamp", "american_odds", "decimal_odds"):
            assert en.get(field) == es.get(field)
        ep, sp = dict(public_truth_pairs(en, "en")), dict(public_truth_pairs(es, "es"))
        assert ep["FORECAST CAPTURE"] == sp["REGISTRO DEL PRONÓSTICO"]
        if price(game):
            assert ep["ORIGINAL PRICE"] == sp["MOMIO ORIGINAL"]
            assert str(price(game)) in sp["MOMIO ORIGINAL"]
            assert sp["ESTADO DEL MOMIO"] == "Momio sin verificar"
        else:
            assert sp["ESTADO DEL MOMIO"] == "Sin momio al registro"
            assert sp["MOMIO ORIGINAL"] == "Sin dato"
        assert "Hora de la casa: sin verificar." in _source_diagnostics(es, "es")
    assert len(MLB_HISTORICAL_AUDIT) == 5
    for item in MLB_HISTORICAL_AUDIT:
        row = historical_audit_row(item, "es")
        assert row["selected_pick"] == f"{item[0]} +2.5"
        assert row["decimal_odds"] == item[2]
        assert row["price_timestamp"] == item[4] < item[3]
        assert not display_decision(row)["report_display_actionable"]
    for lang in ("en", "es"):
        pages = historical_audit_pages(MLB_HISTORICAL_AUDIT[0], lang)
        assert len(pages) == 2
        assert all(page.size == (1080, 1620) for page in pages)
        for page in pages:
            page.close()
