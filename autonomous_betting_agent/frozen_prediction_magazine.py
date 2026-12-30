"""Report Studio's premium paired-page export of immutable research forecasts.

Only report-ready fields from the frozen archive are passed to the legacy
renderer. The form index must never become model probability or expected value.
"""
from io import BytesIO

from .prediction_report_archive import selected_team, price, observed_mx
from .magazine_live_api_enrichment import prepare_report_snapshot_row


def magazine_row(game, language="en"):
    a, h = game["away"], game["home"]
    selected = selected_team(game)
    p = price(game)
    m = game["market"]
    label = "NHL" if game["league"] == "NHL" else "NBA"
    model = "NHL form engine" if label == "NHL" else "NBA experimental form adaptation"
    row = {
        "event": f"{a['name']} vs {h['name']}",
        "away_team": a["name"], "home_team": h["name"],
        "sport": "Hockey" if label == "NHL" else "Basketball", "league": label,
        "season_label": f"{label} regular season",
        "event_start_utc": game["start"], "venue": game["venue"], "venue_type": "indoor",
        "selected_market": "moneyline", "selected_pick": selected["name"],
        "source_mode": "saved-handoff", "odds_status": "UPLOADED_ROW" if p else "MISSING",
        "odds_source": "saved_row" if p else "missing",
        "report_language": language, "report_brand_name": "ABA Signal Pro",
        "report_title": "Daily Sports Analysis",
        "report_provider_calls_allowed": False, "report_enrichment_mode": "provided_data_only",
        "frozen_prediction_timestamp": game["observed"], "target_stake_units": 0,
        "page_two_title": "ADVANCED MARKET ANALYSIS" if language == "en" else "ANÁLISIS AVANZADO DE MERCADO",
        "why_pick_en": f"{model}. {selected['name']} leads the form index by {100*game['gap']:.1f} points. Season 50%, venue 30%, recent 20%. No calibrated win probability or EV.",
        "why_pick_es": f"{'Motor de forma NHL' if label == 'NHL' else 'Adaptación experimental NBA'}. {selected['name']} supera el índice por {100*game['gap']:.1f} puntos. Temporada 50%, sede 30%, reciente 20%. Sin probabilidad calibrada ni VE.",
        "sports_context_summary_en": f"{game['venue']}. {game['day']} {game['time']} CDMX. Frozen {observed_mx(game)} CDMX.",
        "sports_context_summary_es": f"{game['venue']}. {game['day']} {game['time']} CDMX. Congelado {observed_mx(game)} CDMX.",
        "game_source_url": game["source"],
    }
    for side, t in (("away", a), ("home", h)):
        row[f"team_snapshot_{side}_en"] = (
            f"Season {t['season']}. {'Away' if side == 'away' else 'Home'} {t['venue']}. "
            f"Recent {t['recent']}. Form index {t['index']*100:.1f}/100.")
        row[f"team_snapshot_{side}_es"] = (
            f"Temporada {t['season']}. {'Visita' if side == 'away' else 'Local'} {t['venue']}. "
            f"Reciente {t['recent']}. Índice de forma {t['index']*100:.1f}/100.")
    if p:
        row["american_odds"] = p
        row["decimal_odds"] = round(1 + (100/abs(int(p)) if int(p)<0 else int(p)/100), 3)
        row["bookmaker"] = m["book"]
        # The archive records when it captured the selection. It does not
        # attest to the sportsbook quote's exact execution time.
        row["saved_display_price"] = f"{p} ({m['book']}; snapshot)"
        row["sports_context_summary_en"] += f" {m['book']} {p}, unverified snapshot."
        row["sports_context_summary_es"] += f" {m['book']} {p}, momio sin verificar."
    return prepare_report_snapshot_row(row)


def renderer():
    """Install the same export renderer used by Report Studio, once per process."""
    from . import magazine_book_export as book
    if not getattr(book, "_ABA_SALE_READY_TRUTH_CONTRACT_VERSION", None):
        from .magazine_live_api_enrichment import install as install_live
        from .magazine_sale_ready_patch import apply_magazine_sale_ready_patch
        book = apply_magazine_sale_ready_patch(install_live(book))
    from .magazine_report_polish_patch import install
    if not getattr(book, "_ABA_REPORT_STUDIO_BOOTSTRAP", None):
        install()
    return book


def magazine_pages(game, language="en"):
    """One complete Report Studio report; no network fetch or state write."""
    row = magazine_row(game, language)
    book = renderer()
    return book.render_full_magazine_book_pages([row], report_name="ABA Signal Pro",
                                                use_team_logo=False, language=language)


def render_magazine_predictions(games, language="en"):
    """Stream paired reports into a PDF without holding an entire image book in memory."""
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    data = tuple(games)
    if not data:
        raise ValueError("No predictions to export")
    buf = BytesIO()
    c = Canvas(buf, pagesize=(777.6,1166.4))
    c.setTitle(f"ABA Signal Pro | {data[0]['league']} Report Studio")
    for game in data:
        pages = magazine_pages(game, language)
        for page in pages:
            jpg = BytesIO()
            page.convert("RGB").save(jpg, "JPEG", quality=88, optimize=True, subsampling=0)
            jpg.seek(0)
            c.drawImage(ImageReader(jpg), 0, 0, width=777.6, height=1166.4)
            c.showPage()
        for page in pages:
            page.close()
    c.save()
    return buf.getvalue()
