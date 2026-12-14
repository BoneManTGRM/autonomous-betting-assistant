import json
from types import SimpleNamespace

from PIL import ImageDraw
import pandas as pd
import pytest

from autonomous_betting_agent import magazine_book_export as book, magazine_second_page_patch as page
from autonomous_betting_agent import magazine_combo_section_patch as combo
from autonomous_betting_agent.two_page_decision_engine import calculate_row
from autonomous_betting_agent.two_page_decision_export import build_two_page_decision_export


def leg(i):
    return dict(sport="Soccer", event=f"Club {i} vs Team {i}", market_type="moneyline",
                selection=f"Club {i}", model_probability=.6, decimal_odds=2,
                sportsbook="Fixture Book", manual_event_id=f"demo-{i}", captured_at_utc="now",
                source_mode="manual_verified", manual_attestation=True, verification_method="manual")


def test_rendering_one_report_cannot_change_an_unrelated_single_pick():
    module = SimpleNamespace(render_full_magazine_book_pdf=lambda rows: list(rows),
                             render_full_pick_magazine_page=lambda row: row)
    combo.install(module)
    module.render_full_magazine_book_pdf([leg(1), leg(2)])
    assert module.render_full_pick_magazine_page(leg(3)) == leg(3)


def test_percent_units_and_missing_child_forecasts_do_not_inherit_anchor_values():
    row = dict(leg(1), model_probability="1%", confidence="98%", advisory_EV=.96)
    assert calculate_row(row)["model_probability"] == page._anchor_market(row).model_probability == .01
    assert calculate_row(row)["raw_EV"] == -.98
    for key in ("model_probability", "decimal_odds"):
        second = leg(2)
        del second[key]
        matches, diagnostics = page.generate_parlay_candidates(dict(leg(1), advanced_market_rows=[second]))
        assert matches and all(candidate.status == page.PARLAY_BLOCKED for candidate in matches)
        assert all(candidate.combined_probability is None for candidate in matches)
        assert diagnostics["eligible_legs"] == 1


@pytest.mark.parametrize("lang, marker", [("en", "Leg 3"), ("es", "Selección 3")])
def test_three_leg_card_survives_actual_typesetting(monkeypatch, lang, marker):
    original = ImageDraw.ImageDraw.text
    drawn = []
    def capture(draw, xy, text, *args, **kwargs):
        drawn.append(str(text))
        return original(draw, xy, text, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capture)
    report = dict(leg(1), demonstration_mode=True, advanced_market_rows=[leg(2), leg(3)])
    image = page._draw_second_page(book, report, language=lang)
    output = " ".join(drawn)
    assert marker in output and "21.6%" in output
    assert all(f"Club {i}" in output for i in (1, 2, 3))
    assert not image.info.get("_aba_overflow_notes")


def test_five_leg_export_has_same_comparisons_in_both_languages_and_csv():
    rows = [leg(i) for i in range(5)]
    for row in rows:
        del row["captured_at_utc"]
    en, es = [build_two_page_decision_export(pd.DataFrame(rows), lang) for lang in ("en", "es-MX")]
    assert en.page2 == es.page2
    comparisons = json.loads(en.cards.parlay_comparisons_json.iloc[0])
    assert comparisons == es.page2["comparisons"]
    assert [item["leg_count"] for item in comparisons] == [2, 3, 4, 5]
    assert all(item["status"] == "Watchlist" for item in comparisons)
    assert "5-leg parlay" in en.markdown and "Parlay de 5 selecciones" in es.markdown
    assert "Weakest" in en.markdown and "Más débil" in es.markdown
    assert "Provider Capability Audit" not in es.markdown


def test_display_hook_cannot_alter_original_receipt_or_engine_decision(monkeypatch):
    original = page.discover_markets

    def localized(pick, **kwargs):
        return original(dict(pick, final_decision="watchlist"), **kwargs)

    monkeypatch.setattr(page, "discover_markets", localized)
    inputs = [leg(1), leg(2)]
    for row in inputs:
        row.update(timestamp="now", source_mode="current-run", provider_verified=True,
                   provider="Odds API", provider_event_id=row.pop("manual_event_id"))
        del row["captured_at_utc"]
    anchor = dict(inputs[0], advanced_market_rows=inputs[1:])
    result, _ = page.generate_parlay_candidates(anchor)
    assert result[0].status == page.PARLAY_WATCHLIST
    assert result[0].combined_probability == pytest.approx(.36)
    declined, _ = page.generate_parlay_candidates(dict(anchor, final_decision="no bet"))
    assert declined[0].status == page.PARLAY_BLOCKED
