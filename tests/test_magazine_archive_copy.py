"""Archive wording is presentation only and never backfills a price timestamp."""
from PIL import Image, ImageDraw
import pytest

from autonomous_betting_agent import magazine_book_export as book
from autonomous_betting_agent import magazine_sale_ready_patch as cover
from autonomous_betting_agent import magazine_second_page_patch as board
from autonomous_betting_agent.report_display_contract import archive_fields, is_archive


def test_archive_requires_explicit_status_and_separate_price_time():
    row = dict(event_start_utc="2024-01-04T13:30:00Z", captured_at_utc="2025-07-01T12:30:00Z")
    assert not is_archive(row)
    assert is_archive(dict(row, source_mode="historical"))
    assert is_archive(dict(row, event_status="FINAL"))
    assert not is_archive(dict(row, game_status="in_progress"))
    assert dict(archive_fields(row, "en"))["Quote time"] == "Unknown"
    row["price_timestamp"] = "2024-01-04T10:00:00-02:00"
    assert dict(archive_fields(row, "es-MX"))["Hora del momio"] == "2024-01-04 12:00:00 UTC"


@pytest.mark.parametrize("lang", ["en", "es"])
def test_archive_uses_no_entry_prompts_on_either_page(monkeypatch, lang):
    row = dict(event="West vs East", home_team="East", away_team="West", sport="Soccer", sportsbook="Book",
               market_type="moneyline", selection="East", decimal_odds=2, event_status="finished",
               source_mode="historical", event_start_utc="2024-01-04T13:30:00Z")
    drawn = []
    original = ImageDraw.ImageDraw.text

    def capture(draw, xy, text, *args, **kwargs):
        drawn.append(str(text))
        return original(draw, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capture)
    first = cover._overlay_page_one_context(book, Image.new("RGB", (1080, 1620)), row, lang)
    assert not first.info["report_display_actionable"]
    second = board._draw_second_page(book, row, language=lang)
    assert not second.info.get("_aba_overflow_notes")
    output = " ".join(drawn).upper()
    assert ("REGISTRO HISTÓRICO" if lang == "es" else "ARCHIVE NOTES") in output
    assert ("SIN APUESTA" if lang == "es" else "NO BET") in output
    assert ("HORA DEL MOMIO · SIN DATO" if lang == "es" else "QUOTE TIME · UNKNOWN") in output
    for phrase in ("BEFORE ENTRY", "ANTES DE APOSTAR", "CURRENT PRICE", "CANCEL IF", "POR QUÉ LO ELEGIMOS"):
        assert phrase not in output
    if lang == "es":
        assert "DATA UNAVAILABLE" not in output
