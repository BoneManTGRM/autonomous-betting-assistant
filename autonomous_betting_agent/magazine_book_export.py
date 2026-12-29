from __future__ import annotations

from dataclasses import asdict, is_dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import builtins
import math
import os
import random
import re
from typing import Any, Iterable, Mapping
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
from autonomous_betting_agent.report_display_contract import tr as display_tr, localized_content

PAGE_WIDTH = 1080
PAGE_HEIGHT = 1620
MAGAZINE_STYLE_VERSION = "premium_v4_reference_compact_no_market_v10_base_api_data"
NO_MARKET_EXPORT_VERSION = "no_market_metric_v10"
SAFETY_FOOTER = "No guarantees. Bet responsibly. This analysis is for informational purposes only."
TEAM_DATA_FALLBACK = "Data not returned for this event"
PLAYER_DATA_FALLBACK = "Player data not returned for this event"

RED = (190, 30, 28)
BLUE = (19, 66, 108)
BLACK = (13, 14, 16)
PAPER = (244, 235, 211)
CREAM = (255, 248, 230)
GREEN = (61, 205, 84)
DANGER = (225, 67, 62)
TEXT = (14, 17, 21)
NO_VERIFIED = "Data unavailable"
NOT_PROVIDED = "Not provided"

HEADLINE_AREA = (20, 90, 610, 455)
AWAY_HEADLINE_BOX = (36, 100, 600, 200)
VS_BADGE_BOX = (36, 214, 104, 286)
HOME_HEADLINE_BOX = (112, 204, 600, 314)
SEASON_BAR_BOX = (36, 330, 506, 378)
CONTEXT_LINE_BOX = (42, 394, 600, 450)
HERO_IMAGE_BOX = (620, 105, 1050, 455)
METRIC_STRIP_BOX = (20, 456, 1060, 562)

API_SECRET_DEFS = {
    "Odds API": ("ODDS_API_KEY", "THE_ODDS_API_KEY"),
    "SportsDataIO": ("SPORTSDATAIO_API_KEY", "SPORTS_DATA_IO_API_KEY", "SPORTSDATA_API_KEY"),
    "WeatherAPI": ("WEATHERAPI_KEY", "WEATHER_API_KEY"),
    "API-Football": ("API_FOOTBALL_KEY", "APIFOOTBALL_KEY"),
    "Perplexity": ("PERPLEXITY_API_KEY", "PPLX_API_KEY"),
    "NewsAPI": ("NEWSAPI_KEY", "NEWS_API_KEY"),
}
API_SOURCE_DEFS = (
    ("Odds API", ("odds_api_live", "the_odds_api_live", "odds_api_enabled"), ("odds_api_summary", "live_odds_summary", "odds_api_context"), ("odds_source", "bookmaker", "sportsbook", "decimal_price", "odds", "best_price", "market_probability"), True),
    ("SportsDataIO", ("sportsdataio_live", "sportsdataio_enabled"), ("sportsdataio_team_summary", "sportsdataio_context", "sportsdataio_injury_summary", "sportsdataio_game_summary"), (), False),
    ("WeatherAPI", ("weatherapi_live", "weather_live", "weather_enabled"), ("weather_summary", "weather_location", "weather_risk", "venue_weather"), (), False),
    ("API-Football", ("api_football_live", "api_football_enabled"), ("api_football_summary", "api_football_context", "api_football_team_summary", "api_football_lineup_summary"), (), False),
    ("Perplexity", ("perplexity_live", "perplexity_enabled"), ("perplexity_summary", "perplexity_context", "perplexity_news_context"), (), True),
    ("NewsAPI", ("newsapi_live", "newsapi_enabled"), ("newsapi_summary", "news_summary", "news_injury_summary", "breaking_news_summary"), (), False),
)

_FONT_CACHE: dict[tuple[int, bool], ImageFont.ImageFont] = {}
FONT_ROOTS = tuple(Path(p) for p in ("/usr/share/fonts", "/usr/local/share/fonts", "/opt/render/project/.apt/usr/share/fonts", "/app/.apt/usr/share/fonts", "~/.local/share/fonts"))
BOLD_NAMES = ("DejaVuSansCondensed-Bold.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf")
REG_NAMES = ("DejaVuSansCondensed.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf")

ES = {
    "DAILY SPORTS ANALYSIS": "ANÁLISIS DEPORTIVO DIARIO", "PAGE": "PÁGINA", "OF": "DE",
    "TREND": "TENDENCIA", "ODDS": "CUOTA", "CONFIDENCE": "CONFIANZA", "EDGE": "VENTAJA",
    "EV": "VE", "UNITS": "UNIDADES", "RISK": "RIESGO", "WHY WE PICKED IT": "POR QUÉ LO ELEGIMOS",
    "PRO BETTOR EVIDENCE": "EVIDENCIA PRO", "TEAM SNAPSHOTS": "RESUMEN EQUIPOS",
    "PLAYER / INJURY NOTES": "JUGADORES / LESIONES", "RISK DESK": "RIESGO",
    "MATCHUP NOTES": "NOTAS DEL PARTIDO", "CHAIN BETTING NOTES": "NOTAS PARLAY",
    "FINAL": "FINAL", "RECOMMENDATION": "RECOMENDACIÓN", "BOOK": "CASA", "LINE": "LÍNEA",
    "ODDS ROW": "FILA DE MOMIO", "ACTIVE APIS": "APIS ACTIVAS", "INACTIVE": "INACTIVAS",
    "VOLUME OK": "VOLUMEN OK", "VOLUME_OK": "VOLUMEN OK", "PLAY SMALL": "JUGAR PEQUEÑO",
    "PLAY STANDARD": "JUGAR NORMAL", "NO PLAY": "NO JUGAR",
    "DEMONSTRATION DATA": "DATOS DE DEMOSTRACIÓN",
    "DEMONSTRATION ONLY": "SOLO DEMOSTRACIÓN",
    "DEMO PRICE - NOT LIVE API": "CUOTA DE DEMOSTRACIÓN - NO ES API EN VIVO",
    "SOCCER REGULAR SEASON": "FÚTBOL - TEMPORADA REGULAR",
    "MONEYLINE": "GANADOR",
    "Demonstration only": "Solo demostración",
    "Not current betting advice": "No es consejo de apuesta actual",
    "Replace all prices first": "Reemplazar primero todas las cuotas",
    "Not used for this validation fixture": "No se usó para este caso de validación",
    "No live: Odds": "Sin datos en vivo: Cuotas",
    "Context": "Contexto",
    'Negative edge at current price.': 'Ventaja negativa con la cuota actual.',
    'Do not play unless price improves.': 'No jugar salvo que la cuota mejore.',
    'Recheck odds and key news.': 'Revisar cuotas y noticias clave.',
    'Do not chain negative-EV picks.': 'No encadenar señales con VE negativo.',
    'Avoid parlays unless edge turns positive.': 'Evitar parlays salvo que la ventaja sea positiva.',
    'Recheck price before including.': 'Revisar la cuota antes de incluir.',
    'Price check required before entry.': 'Revisar cuota antes de entrar.',
    'Use only if the line remains playable and key news does not change.': 'Revisar si mejora la línea.',
    SAFETY_FOOTER: "No garantizamos resultados. Apuesta responsablemente. Este análisis es solo informativo.",
}
COUNTRY_ES = {"iraq": "Irak", "iran": "Irán", "france": "Francia", "germany": "Alemania", "ecuador": "Ecuador", "australia": "Australia", "paraguay": "Paraguay", "netherlands": "Países Bajos", "tunisia": "Túnez", "egypt": "Egipto", "ivory coast": "Costa de Marfil", "curacao": "Curazao", "curaçao": "Curazao", "senegal": "Senegal", "norway": "Noruega", "algeria": "Argelia", "jordan": "Jordania", "argentina": "Argentina", "spain": "España", "england": "Inglaterra", "mexico": "México", "italy": "Italia", "brazil": "Brasil", "portugal": "Portugal", "canada": "Canadá", "japan": "Japón", "south korea": "Corea del Sur", "new zealand": "Nueva Zelanda", "czech republic": "República Checa"}


def _row(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if is_dataclass(value):
        return asdict(value)
    if hasattr(value, "to_dict"):
        data = value.to_dict()
        return data if isinstance(data, Mapping) else {}
    return getattr(value, "__dict__", {}) or {}


def _bad(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or str(value).strip().lower() in {"", "nan", "none", "null", "n/a", "na", "nat", "--"}


def _useful(value: Any) -> bool:
    if _bad(value):
        return False
    text = str(value).strip().lower()
    if text in {"false", "0", "no", "not available", "unavailable", "data unavailable", "none available"}:
        return False
    return not any(token in text for token in ("not returned", "not available", "no data", "api key missing", "payment required"))


def _get(row: Any, *keys: str, default: str = "") -> str:
    data = _row(row)
    for key in keys:
        value = data.get(key)
        if not _bad(value):
            return str(value).strip()
    return default


def _num(row: Any, *keys: str) -> float | None:
    for key in keys:
        value = _row(row).get(key)
        if _bad(value):
            continue
        try:
            return float(str(value).replace("%", "").replace(",", ""))
        except Exception:
            continue
    return None


def _lang(row: Any = None, explicit: str | None = None) -> str:
    raw = explicit or _get(row, "report_language", "language", "lang", default="")
    text = str(raw or "").lower()
    return "es" if text.startswith("es") or "español" in text or "espanol" in text else "en"


def _team_label(team: str, lang: str) -> str:
    text = str(team or "").strip()
    return COUNTRY_ES.get(text.lower(), text) if lang == "es" else text


def _tr(value: Any, lang: str) -> str:
    if _bad(value):
        return NO_VERIFIED if lang == "en" else "Dato no disponible"
    text = display_tr(value, lang)
    if text != str(value) and lang == "es":
        return text
    if lang != "es":
        return text.replace("TENDENCIA", "TREND")
    if text in ES:
        return ES[text]
    low = text.strip().lower()
    if low in COUNTRY_ES:
        return COUNTRY_ES[low]
    phrase_replacements = (
        ("SOCCER REGULAR SEASON", "FÚTBOL - TEMPORADA REGULAR"),
        ("Line movement: Verify current market before entry", "Movimiento de línea: verificar el mercado actual antes de entrar"),
        ("Demonstration only - not current betting advice", "Solo demostración; no es consejo de apuesta actual"),
        ("DEMO PRICE - NOT LIVE API", "CUOTA DE DEMOSTRACIÓN - NO ES API EN VIVO"),
        ("DEMONSTRATION DATA", "DATOS DE DEMOSTRACIÓN"),
        ("DEMONSTRATION ONLY", "SOLO DEMOSTRACIÓN"),
        ("Negative edge at current " + "price", "Ventaja negativa con la cuota actual"),
        ("Do not play unless price " + "improves", "No jugar salvo que la cuota mejore"),
        ("Recheck odds and key " + "news", "Revisar cuotas y noticias clave"),
        ("Do not chain negative-EV " + "picks", "No encadenar señales con VE negativo"),
        ("Avoid parlays unless edge turns " + "positive", "Evitar parlays salvo que la ventaja sea positiva"),
        ("Recheck price before " + "including", "Revisar la cuota antes de incluir"),
        ("Price check required before " + "entry", "Revisar cuota antes de entrar"),
        ("Use only if the line remains playable and key news does not " + "change", "Revisar si mejora la línea"),
    )
    for old, new in phrase_replacements:
        text = re.sub(re.escape(old) + r"\.?", new + ".", text, flags=re.I)
    text = re.sub(r"\bMONEYLINE\b", "GANADOR", text, flags=re.I)
    text = re.sub(r"\bSOCCER\b", "FÚTBOL", text, flags=re.I)
    text = re.sub(r"\bCONTEXT\s*:", "CONTEXTO:", text, flags=re.I)
    text = re.sub(r"\bFIFA WORLD CUP\b", "COPA MUNDIAL FIFA", text, flags=re.I)
    text = re.sub(r"\bREGULAR SEASON\b", "TEMPORADA REGULAR", text, flags=re.I)
    text = re.sub(r"\bGAME TOTAL\b", "TOTAL DEL PARTIDO", text, flags=re.I)
    text = re.sub(r"\bOVER\b", "MÁS DE", text, flags=re.I)
    text = re.sub(r"\bUNDER\b", "MENOS DE", text, flags=re.I)
    return text


def _page_label(page_number: int, total_pages: int, lang: str) -> str:
    return f"PÁGINA {page_number} DE {total_pages}" if lang == "es" else f"PAGE {page_number} OF {total_pages}"


def _clean(value: Any, upper: bool = False) -> str:
    if _bad(value):
        return NO_VERIFIED
    text = re.sub(r"\s+", " ", str(value).replace("_", " ").strip())
    return text.upper() if upper else text


def _fmt(value: Any, kind: str = "") -> str:
    if _bad(value):
        return NO_VERIFIED
    try:
        num = float(str(value).replace("%", "").replace(",", ""))
        if kind == "odds":
            if abs(num) >= 100 and num.is_integer():
                return f"{int(num):+d}" if num > 0 else str(int(num))
            return f"{num:.2f}".rstrip("0").rstrip(".")
        if kind == "ev":
            return f"{num:+.3f}" if abs(num) < 1 else f"{num:+.2f}"
        if kind == "unit":
            return f"{num:.1f}" if abs(num) < 10 else f"{num:.0f}"
        return f"{num:.2f}".rstrip("0").rstrip(".")
    except Exception:
        return _clean(value, kind == "risk")


def _pct(num: float | None) -> str:
    if num is None:
        return NO_VERIFIED
    num = num / 100 if abs(num) > 1 else num
    if 0 < num < .01 or .99 < num < 1:
        if num < .0001:
            return "<0.01%"
        if num > .9999:
            return ">99.99%"
        return f"{num * 100:.2f}".rstrip("0").rstrip(".") + "%"
    return f"{num:.0%}"


def _edge(num: float | None) -> str:
    if num is None:
        return NO_VERIFIED
    num = num / 100 if abs(num) > 1 else num
    return f"{num:+.1%}"


def _split(value: Any) -> list[str]:
    if _bad(value):
        return []
    return [part.strip(" -•") for part in str(value).replace("•", "\n").replace(";", "\n").replace("|", "\n").splitlines() if part.strip(" -•")]


def _dedupe(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip()
        key = text.lower().replace("the ", "")
        if text and key not in seen:
            out.append(text)
            seen.add(key)
    return out


def _secret_lookup(names: Iterable[str]) -> str:
    names = tuple(names)
    getter = getattr(builtins, "get_secret", None)
    if callable(getter):
        try:
            value = str(getter(*names) or "").strip()
            if value:
                return value
        except Exception:
            pass
    try:
        import streamlit as st  # type: ignore
        secrets = getattr(st, "secrets", {})
        for name in names:
            try:
                value = str(secrets.get(name, "") or "").strip()
            except Exception:
                value = ""
            if value:
                return value
    except Exception:
        pass
    for name in names:
        value = str(os.getenv(name, "") or "").strip()
        if value:
            return value
    return ""


def configured_api_sources() -> list[str]:
    return [name for name in API_SECRET_DEFS if _secret_lookup(API_SECRET_DEFS[name])]


def _truthy(value: Any) -> bool | None:
    if _bad(value):
        return None
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "live", "active", "enabled", "ok", "available"}:
        return True
    if text in {"0", "false", "no", "n", "inactive", "disabled", "failed", "unavailable", "missing", "unpaid"}:
        return False
    return None


def _any_useful(row: Any, keys: Iterable[str]) -> bool:
    data = _row(row)
    return any(_useful(data.get(key)) for key in keys)


def _name_matches(name: str, values: Iterable[str]) -> bool:
    target = name.lower().replace("the ", "")
    return any(target in value.lower().replace("the ", "") for value in values)


def api_provenance(row: Any) -> dict[str, list[str]]:
    data = _row(row)
    explicit_active = _split(data.get("api_sources_active") or data.get("api_sources_used"))
    explicit_inactive = _split(data.get("api_sources_inactive"))
    active: list[str] = []
    no_data: list[str] = []
    inactive: list[str] = []
    for name, live_keys, data_keys, support_keys, requires_live in API_SOURCE_DEFS:
        live_values = [_truthy(data.get(key)) for key in live_keys if key in data]
        live = next((value for value in live_values if value is not None), None)
        primary = _any_useful(row, data_keys)
        support = _any_useful(row, support_keys)
        configured = bool(_secret_lookup(API_SECRET_DEFS.get(name, ())))
        if _name_matches(name, explicit_inactive) or live is False:
            inactive.append(name)
        elif _name_matches(name, explicit_active) or primary or configured or (live is True and (primary or support)):
            active.append(name)
        elif live is True:
            no_data.append(name)
        elif requires_live and support:
            inactive.append(name)
        else:
            inactive.append(name)
    active = _dedupe(active)
    no_data = _dedupe(name for name in no_data if name not in active)
    inactive = _dedupe(name for name in inactive if name not in active and name not in no_data)
    return {"active_sources": active, "available_no_data_sources": no_data, "inactive_sources": inactive}


def api_provenance_lines(row: Any) -> list[str]:
    prov = api_provenance(row)
    lines: list[str] = []
    if prov["active_sources"]:
        lines.append("Active APIs: " + " · ".join(prov["active_sources"]))
    if prov["inactive_sources"]:
        lines.append("Inactive: " + " · ".join(prov["inactive_sources"]))
    return lines


def _sport_kind(row: Any) -> str:
    data = _row(row)
    text = " ".join(str(data.get(key, "")) for key in ("sport", "league", "event", "game", "matchup", "event_name")).lower()
    if any(token in text for token in ("mma", "ufc", "boxing", "fighter")):
        return "combat"
    if any(token in text for token in ("soccer", "fifa", "football", "world cup", "uefa", "liga")):
        return "soccer"
    if any(token in text for token in ("mlb", "baseball", "dodgers", "twins", "yankees")):
        return "baseball"
    return "generic"


def _blocked_terms() -> tuple[str, ...]:
    return ("api-" + "mma", "fight" + " news", "weight" + " cut", "camp" + " updates")


def _filter_sport_text(items: Iterable[str], row: Any) -> list[str]:
    if _sport_kind(row) == "combat":
        return [str(item) for item in items if _useful(item)]
    return [str(item) for item in items if _useful(item) and not any(term in str(item).lower() for term in _blocked_terms())]


def _items_from_keys(row: Any, keys: Iterable[str], fallback: list[str], limit: int) -> list[str]:
    data = _row(row)
    out: list[str] = []
    for key in keys:
        out += _split(data.get(key))
    return (_filter_sport_text(out, row) or fallback)[:limit]


def _active_note(row: Any) -> str:
    active = " · ".join(api_provenance(row)["active_sources"])
    return f"Active APIs checked: {active}." if active else "No active API source was detected for this row."


def _team_items(row: Any, side: str = "") -> list[str]:
    keys = (f"{side}_team_form", f"{side}_team_record", f"{side}_recent_results", f"{side}_sportsdataio_team_summary", f"{side}_api_football_team_summary", "sportsdataio_team_summary", "sportsdataio_context", "api_football_team_summary", "api_football_context", "team_stats_summary", "home_team_form", "away_team_form", "recent_results", "news_summary", "newsapi_summary")
    kind = _sport_kind(row)
    if kind == "soccer":
        fallback = ["Team form data was not returned for this soccer event.", _active_note(row), "Check lineup and news updates before publishing."]
    elif kind == "baseball":
        fallback = ["Team form data was not returned for this baseball event.", _active_note(row), "Check lineup, bullpen, and news updates before publishing."]
    elif kind == "combat":
        fallback = ["Combat profile data was not returned by active sources.", _active_note(row), "Confirm combat news before publishing."]
    else:
        fallback = [TEAM_DATA_FALLBACK, _active_note(row), "Use team form, injuries, and price movement before publishing."]
    return _items_from_keys(row, keys, fallback, 4)


def _injury_items(row: Any, prefix: str) -> list[str]:
    keys = (f"{prefix}_injuries", f"{prefix}_injury_report", f"{prefix}_lineup_status", f"{prefix}_player_notes", "injury_report", "injuries", "lineup_status", "key_players", "home_injuries", "away_injuries", "sportsdataio_injury_summary", "api_football_lineup_summary", "news_injury_summary")
    kind = _sport_kind(row)
    if kind == "soccer":
        fallback = ["Lineup and injury data were not returned for this soccer event.", _active_note(row)]
    elif kind == "baseball":
        fallback = ["Lineup and injury data were not returned for this baseball event.", _active_note(row)]
    elif kind == "combat":
        fallback = ["Combat injury/news data was not returned by active sources.", _active_note(row)]
    else:
        fallback = [PLAYER_DATA_FALLBACK, _active_note(row), "Confirm lineup/injury news before placing the bet."]
    return _items_from_keys(row, keys, fallback, 3)


def _matchup_items(row: Any) -> list[str]:
    keys = ("weather_summary", "venue_note", "weather_location", "weather_risk", "news_summary", "newsapi_summary", "api_football_context", "api_football_summary", "sportsdataio_context", "sportsdataio_game_summary", "sports_context_summary", "matchup_note", "matchup_notes", "perplexity_context", "perplexity_summary")
    return _items_from_keys(row, keys, ["Context was not returned for this event.", _active_note(row), "Recheck price before publishing."], 3)


def _odds_row_label(row: Any) -> str:
    if "Odds API" in api_provenance(row)["active_sources"]:
        source = _row(row).get("odds_source") or _row(row).get("data_source")
        return str(source or "Odds API")
    source = str(_row(row).get("odds_source") or _row(row).get("data_source") or "").strip()
    if source and "odds api" not in source.lower():
        return source
    return "uploaded/cached row"


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    key = (max(1, int(size)), bool(bold))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    names = BOLD_NAMES if bold else REG_NAMES
    for name in names:
        try:
            font = ImageFont.truetype(name, key[0])
            _FONT_CACHE[key] = font
            return font
        except Exception:
            pass
    for root in FONT_ROOTS:
        root = root.expanduser()
        if not root.exists():
            continue
        for name in names:
            for path in root.rglob(name):
                try:
                    font = ImageFont.truetype(str(path), key[0])
                    _FONT_CACHE[key] = font
                    return font
                except Exception:
                    pass
    raise RuntimeError("No scalable TTF font found for magazine rendering. Install DejaVu or Liberation fonts.")


def _fit(text: str, width: int, start: int, minimum: int = 12, bold: bool = True) -> ImageFont.ImageFont:
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    for size in range(int(start), max(1, int(minimum)) - 1, -1):
        font = _font(size, bold)
        if draw.textbbox((0, 0), str(text), font=font)[2] <= width:
            return font
    return _font(max(1, int(minimum)), bold)


def _line_height(font: ImageFont.ImageFont) -> int:
    return getattr(font, "size", 18) + 4


def _rect_w(rect: tuple[int, int, int, int]) -> int:
    return rect[2] - rect[0]


def _rect_h(rect: tuple[int, int, int, int]) -> int:
    return rect[3] - rect[1]


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    box = draw.textbbox((0, 0), str(text), font=font)
    return int(box[2] - box[0])


def _intersects(a: tuple[int, int, int, int], b: tuple[int, int, int, int], padding: int = 0) -> bool:
    return not (a[2] + padding <= b[0] or b[2] + padding <= a[0] or a[3] + padding <= b[1] or b[3] + padding <= a[1])


def _contained(outer: tuple[int, int, int, int], inner: tuple[int, int, int, int]) -> bool:
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def _split_long_word_to_width(draw: ImageDraw.ImageDraw, word: str, font: ImageFont.ImageFont, max_width: int, remaining: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for ch in str(word):
        trial = current + ch
        if _text_width(draw, trial, font) <= max_width or not current:
            current = trial
        else:
            chunks.append(current)
            if len(chunks) >= remaining:
                return chunks
            current = ch
    if current and len(chunks) < remaining:
        chunks.append(current)
    return chunks


def _wrap_text_to_box(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int, max_lines: int) -> list[str]:
    words = str(text or "").replace("\n", " ").split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else f"{current} {word}"
        if _text_width(draw, trial, font) <= max_width:
            current = trial
            continue
        if current:
            lines.append(current)
            if len(lines) >= max_lines:
                return lines[:max_lines]
            current = ""
        if _text_width(draw, word, font) <= max_width:
            current = word
            continue
        broken = _split_long_word_to_width(draw, word, font, max_width, max_lines - len(lines))
        lines.extend(broken[:-1])
        if len(lines) >= max_lines:
            return lines[:max_lines]
        current = broken[-1] if broken else ""
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines or [""]


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, width: int, max_lines: int | None = None) -> list[str]:
    return _wrap_text_to_box(draw, text, font, width, max_lines or 999)


def _ellipsize_to_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> str:
    text = str(text or "")
    if _text_width(draw, text, font) <= max_width:
        return text
    suffix = "…"
    while text and _text_width(draw, text + suffix, font) > max_width:
        text = text[:-1]
    return f"{text}{suffix}" if text else suffix


def _fit_lines_to_box(draw: ImageDraw.ImageDraw, text: str, box: tuple[int, int, int, int], max_font: int, min_font: int, max_lines: int, bold: bool = True) -> tuple[ImageFont.ImageFont, list[str]]:
    label = " ".join(str(text or "").upper().split())
    for size in range(int(max_font), int(min_font) - 1, -1):
        font = _font(size, bold)
        line_sets = [[label]] if _text_width(draw, label, font) <= _rect_w(box) else []
        line_sets.append(_wrap_text_to_box(draw, label, font, _rect_w(box), max(1, len(label) + 1)))
        for lines in line_sets:
            if lines and len(lines) <= max_lines and len(lines) * _line_height(font) <= _rect_h(box) and all(_text_width(draw, line, font) <= _rect_w(box) for line in lines):
                return font, lines
    font = _font(max(1, int(min_font)), bold)
    lines = _wrap_text_to_box(draw, label, font, _rect_w(box), max_lines)
    return font, [_ellipsize_to_width(draw, line, font, _rect_w(box)) for line in lines[:max_lines]]


def _draw_headline_name(draw: ImageDraw.ImageDraw, text: str, box: tuple[int, int, int, int], color: tuple[int, int, int], max_font: int, min_font: int = 6, max_lines: int = 2) -> list[tuple[int, int, int, int]]:
    font, lines = _fit_lines_to_box(draw, text, box, max_font, min_font, max_lines, True)
    line_h = _line_height(font)
    total_h = min(_rect_h(box), len(lines) * line_h)
    y = box[1] + max(0, (_rect_h(box) - total_h) // 2)
    boxes: list[tuple[int, int, int, int]] = []
    for line in lines:
        if y + line_h > box[3]:
            break
        safe_line = _ellipsize_to_width(draw, line, font, _rect_w(box))
        width = _text_width(draw, safe_line, font)
        draw.text((box[0], y), safe_line, font=font, fill=color)
        boxes.append((box[0], y, box[0] + width, y + line_h))
        y += line_h
    return boxes


def _draw_small_text_box(draw: ImageDraw.ImageDraw, text: str, box: tuple[int, int, int, int], color: tuple[int, int, int], max_font: int, min_font: int = 8, bold: bool = False, max_lines: int = 2) -> list[tuple[int, int, int, int]]:
    font, lines = _fit_lines_to_box(draw, text, box, max_font, min_font, max_lines, bold)
    y = box[1]
    line_h = _line_height(font)
    boxes: list[tuple[int, int, int, int]] = []
    for line in lines:
        if y + line_h > box[3]:
            break
        safe_line = _ellipsize_to_width(draw, line, font, _rect_w(box))
        width = _text_width(draw, safe_line, font)
        draw.text((box[0], y), safe_line, font=font, fill=color)
        boxes.append((box[0], y, box[0] + width, y + line_h))
        y += line_h
    return boxes


def _headline_context_lines(row: Any) -> list[str]:
    ctx: list[str] = []
    for key in ("preview_summary", "game_summary", "sports_context_summary", "short_reason", "decision_reasons"):
        ctx += _split(_row(row).get(key))
    return ctx or ["Context unavailable."]


def _draw_matchup_headlines(draw: ImageDraw.ImageDraw, away_label: str, home_label: str, sport: str, row: Any, lang: str) -> dict[str, list[tuple[int, int, int, int]]]:
    draw.rectangle(HEADLINE_AREA, fill=PAPER)
    away_boxes = _draw_headline_name(draw, away_label, AWAY_HEADLINE_BOX, RED, 60, 6, 2)
    draw.rounded_rectangle(VS_BADGE_BOX, radius=7, fill=CREAM, outline=BLACK, width=2)
    _draw_headline_name(draw, "V", (VS_BADGE_BOX[0] + 14, VS_BADGE_BOX[1] + 10, VS_BADGE_BOX[2] - 14, VS_BADGE_BOX[3] - 10), BLACK, 34, 10, 1)
    home_boxes = _draw_headline_name(draw, home_label, HOME_HEADLINE_BOX, BLUE, 52, 6, 2)
    season = _tr(_get(row, "season_label", "event_stage", "competition_round", default=f"{sport} REGULAR SEASON"), lang).upper()
    draw.rectangle(SEASON_BAR_BOX, fill=BLACK)
    season_boxes = _draw_small_text_box(draw, season, (SEASON_BAR_BOX[0] + 18, SEASON_BAR_BOX[1] + 9, SEASON_BAR_BOX[2] - 14, SEASON_BAR_BOX[3] - 6), CREAM, 25, 8, True, 1)
    context_boxes = _draw_small_text_box(draw, _tr(_headline_context_lines(row)[0], lang), CONTEXT_LINE_BOX, TEXT, 18, 8, False, 2)
    return {"away": away_boxes, "home": home_boxes, "season": season_boxes, "context": context_boxes}


def _txt_auto(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, width: int, height: int, start: int, minimum: int, fill: Any, bold: bool = False, max_lines: int | None = None) -> int:
    if max_lines == 1:
        font = _fit(str(text), width, start, minimum, bold)
        draw.text((x, y), _ellipsize_to_width(draw, str(text), font, width), font=font, fill=fill)
        return y + _line_height(font)
    for size in range(start, minimum - 1, -1):
        font = _font(size, bold)
        lines = _wrap(draw, str(text), font, width, max(1, len(str(text)) + 1))
        if lines and (max_lines is None or len(lines) <= max_lines) and len(lines) * _line_height(font) <= height:
            for line in lines:
                draw.text((x, y), _ellipsize_to_width(draw, line, font, width), font=font, fill=fill)
                y += _line_height(font)
            return y
    font = _font(minimum, bold)
    bottom = y + height
    for line in _wrap(draw, str(text), font, width, max_lines):
        if y + _line_height(font) > bottom:
            break
        draw.text((x, y), _ellipsize_to_width(draw, line, font, width), font=font, fill=fill)
        y += _line_height(font)
    return y


def _game(row: Any) -> str:
    return _get(row, "event", "game", "event_name", "matchup", default="Unknown Matchup")


def _teams(row: Any) -> tuple[str, str]:
    away = _get(row, "away_team", "team_a", "team1")
    home = _get(row, "home_team", "team_b", "team2")
    if away and home:
        return away, home
    game = _game(row)
    for sep in (" at ", " vs ", " VS ", " v ", " @ "):
        if sep in game:
            left, right = game.split(sep, 1)
            return left.strip(), right.strip()
    return _get(row, "team", default="Team A"), _get(row, "opponent", default="Team B")


def _pick(row: Any) -> str:
    return _get(row, "prediction", "exact_bet", "pick", "selection", "recommended_action", "consumer_action", default=NOT_PROVIDED)


def sanitize_image_filename(value: str, suffix: str = "", extension: str = "png") -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "_", str(value or "magazine").lower()).strip("_") or "magazine"
    extra = re.sub(r"[^A-Za-z0-9]+", "_", str(suffix or "").lower()).strip("_")
    return f"{base + '_' + extra if extra else base}.{(extension or 'png').lstrip('.')}"


def pick_full_page_filename(pick: Any, index: int, extension: str = "png") -> str:
    return sanitize_image_filename(f"pick_{index + 1:02d}_{_game(pick)}", "full_page", extension)


def _load_image(value: Any) -> Image.Image | None:
    try:
        if isinstance(value, (bytes, bytearray)):
            return Image.open(BytesIO(value)).convert("RGBA")
        if isinstance(value, Image.Image):
            return value.convert("RGBA")
        if isinstance(value, (str, Path)) and Path(value).expanduser().exists():
            return Image.open(value).convert("RGBA")
    except Exception:
        return None
    return None


def _resample() -> int:
    return getattr(getattr(Image, "Resampling", Image), "LANCZOS")


def _cover(img: Image.Image, size: tuple[int, int], anchor_y: float = 0.5) -> Image.Image:
    width, height = size
    scale = max(width / max(1, img.width), height / max(1, img.height))
    resized = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), _resample())
    x = max(0, (resized.width - width) // 2)
    y = int(max(0, resized.height - height) * max(0, min(1, anchor_y)))
    return resized.crop((x, y, x + width, y + height))


def _paper(seed: int) -> Image.Image:
    rng = random.Random(seed)
    img = Image.new("RGBA", (PAGE_WIDTH, PAGE_HEIGHT), PAPER + (255,))
    draw = ImageDraw.Draw(img, "RGBA")
    for _ in range(130):
        x, y = rng.randint(0, PAGE_WIDTH - 1), rng.randint(0, PAGE_HEIGHT - 1)
        tone = rng.randint(20, 125)
        draw.rectangle((x, y, x + 1, y + 1), fill=(tone, tone, tone, rng.randint(4, 14)))
    draw.rectangle((10, 10, PAGE_WIDTH - 10, PAGE_HEIGHT - 10), outline=RED + (230,), width=4)
    draw.rectangle((17, 17, PAGE_WIDTH - 17, PAGE_HEIGHT - 17), outline=BLACK + (200,), width=2)
    return img


def _hero(img: Image.Image, background: Any, mode: str, opacity: float) -> None:
    draw = ImageDraw.Draw(img, "RGBA")
    loaded = _load_image(background)
    mode = str(mode or "hero_right").lower()
    if loaded and mode == "full_page":
        layer = _cover(loaded, (PAGE_WIDTH, PAGE_HEIGHT)).filter(ImageFilter.GaussianBlur(0.8))
        layer = ImageEnhance.Color(layer).enhance(0.4)
        layer.putalpha(int(255 * min(max(opacity, 0.08), 0.12)))
        img.alpha_composite(layer, (0, 0))
        img.alpha_composite(Image.new("RGBA", (PAGE_WIDTH, PAGE_HEIGHT), PAPER + (155,)), (0, 0))
        return
    if loaded and mode != "none":
        slot = _cover(loaded, (430, 350), 0.18)
        slot = ImageEnhance.Color(slot).enhance(1.05)
        slot = ImageEnhance.Contrast(slot).enhance(1.15)
        slot.putalpha(Image.new("L", (430, 350), int(255 * min(max(opacity, 0.90), 0.98))))
        img.alpha_composite(slot, (620, 105))
        draw.rectangle((620, 105, 1050, 455), outline=BLACK + (205,), width=3)
        return
    draw.rectangle((620, 105, 1050, 455), fill=BLUE + (245,), outline=BLACK + (205,), width=3)
    for i in range(12):
        draw.line((620 + i * 25, 420, 850 + i * 25, 120), fill=RED + (210,), width=9)


def _initials(text: str) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", str(text).upper())
    return "".join(part[0] for part in parts[:3]) or "TM"


def _badge(img: Image.Image, draw: ImageDraw.ImageDraw, label: str, x: int, y: int, width: int, height: int, color: tuple[int, int, int], *_args: Any, **_kwargs: Any) -> None:
    draw.rounded_rectangle((x, y, x + width, y + height), radius=8, fill=color, outline=CREAM, width=2)
    text = _initials(label)[:3]
    font = _fit(text, width - 8, max(20, height // 2), 8, True)
    box = draw.textbbox((0, 0), text, font=font)
    draw.text((x + (width - box[2] + box[0]) / 2, y + (height - box[3] + box[1]) / 2 - 2), text, font=font, fill="white")


def _section(draw: ImageDraw.ImageDraw, x: int, y: int, width: int, height: int, title: str, color: tuple[int, int, int], lang: str) -> None:
    label = _tr(title, lang).upper()
    draw.rounded_rectangle((x, y, x + width, y + height), radius=14, fill=CREAM + (255,), outline=BLACK + (238,), width=3)
    draw.rounded_rectangle((x, y, x + width, y + 56), radius=10, fill=color)
    draw.text((x + 18, y + 11), label, font=_fit(label, width - 36, 33, 18, True), fill=CREAM)


def _bullets_auto(draw: ImageDraw.ImageDraw, x: int, y: int, items: list[str], width: int, height: int, color: tuple[int, int, int], start: int = 22, minimum: int = 10, limit: int | None = None, lang: str = "en") -> None:
    data = [_tr(item, lang) for item in (items[:limit] if limit is not None else items)]
    chosen = _font(max(5, minimum))
    blocks: list[list[str]] = []
    for size in range(start, max(5, minimum) - 1, -1):
        font = _font(size)
        trial = [_wrap_text_to_box(draw, item, font, width - 30, 4) for item in data]
        needed = sum(max(1, len(block)) * _line_height(font) + 8 for block in trial)
        if needed <= height:
            chosen, blocks = font, trial
            break
    if not blocks:
        blocks = [_wrap_text_to_box(draw, item, chosen, width - 30, 4) for item in data]
    bottom = y + height
    for block in blocks:
        if y + _line_height(chosen) > bottom:
            break
        draw.ellipse((x, y + 8, x + 12, y + 20), fill=color)
        for line in block:
            if y + _line_height(chosen) > bottom:
                break
            draw.text((x + 25, y), _ellipsize_to_width(draw, line, chosen, width - 30), font=chosen, fill=TEXT)
            y += _line_height(chosen)
        y += 8


def _items(row: Any, keys: Iterable[str], fallback: list[str], limit: int, lang: str = "en") -> list[str]:
    data = _row(row)
    values: list[str] = []
    for key in keys:
        values.extend(_split(data.get(key)))
    if not values:
        values = list(fallback)
    return [_tr(item, lang) for item in values[:limit]]


def _report_probability(row: Any) -> float | None:
    from autonomous_betting_agent.report_product_layer import model_probability
    return model_probability(_row(row))[0]


def _why(row: Any, lang: str) -> list[str]:
    from autonomous_betting_agent.report_public_quality import is_saved_source
    data = _row(row)
    if _get(data, "model_probability_source").lower() in {"market_baseline_only", "market_baseline"}:
        return (["Referencia del mercado.", "Falta pronóstico independiente.", "Sin valor esperado del modelo."]
                if lang == "es" else
                ["Market baseline only.", "Independent forecast missing.", "Model EV unavailable."])
    supplied, _reason = localized_content(data, ("why_bullets", "why_pick", "analysis_summary", "reason", "explanation"), lang)
    if supplied:
        return [supplied]
    p = _pct(_report_probability(row))
    if p == NO_VERIFIED:
        if lang == "es":
            return ["Falta la probabilidad del modelo.", "Valor esperado no disponible.",
                    "Verifica el momio y la fuente antes de publicar."]
        return ["Model probability not supplied.", "Expected value unavailable.",
                "Check the price and source before publishing."]
    source = _get(row, "model_probability_source", "confidence_source")
    pick_label = _tr(_pick(row), lang)
    source_supplied = bool(source and source not in {'model_probability', 'missing_model_probability', 'EMPTY_WITH_REASON'})
    if lang == 'es':
        rows = [f'P del modelo: {p} · {pick_label}.']
        rows.append(f'Fuente: {source}.' if source_supplied else 'No se proporcionó la fuente del modelo.')
        rows.append('Estimación; no es precisión validada.')
        rows.append('VE con cuota guardada; verificar cuota actual.' if is_saved_source(data) else 'Confirmar cuota antes de apostar.')
    else:
        rows = [f'Model P: {p} · {pick_label}.']
        rows.append(f'Source: {source}.' if source_supplied else 'Model source not supplied.')
        rows.append('Estimate, not validated accuracy.')
        rows.append('Stored-price EV; verify current price.' if is_saved_source(data) else 'Confirm current price before entry.')

    return rows


def _pairs(row: Any, lang: str) -> list[tuple[str, str]]:
    prov = api_provenance(row)
    rows = [("ODDS ROW", _odds_row_label(row)), ("BOOK", _get(row, "bookmaker", "sportsbook", default=NO_VERIFIED)), ("LINE", _get(row, "line_movement", "price_movement", "price_move", default=NO_VERIFIED))]
    if prov["active_sources"]:
        rows.append(("ACTIVE APIS", " · ".join(prov["active_sources"])))
    if prov["inactive_sources"]:
        rows.append(("INACTIVE", " · ".join(prov["inactive_sources"])))
    return [(_tr(label, lang), _tr(_clean(value), lang)) for label, value in rows if value != NO_VERIFIED][:5]


def _team_snapshot(img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int, width: int, team: str, color: tuple[int, int, int], lang: str, row: Any | None = None, side: str = "") -> None:
    label = _team_label(team, lang)
    _badge(img, draw, label, x, y, 50, 50, color)
    draw.text((x + 66, y + 9), label.upper(), font=_fit(label.upper(), width - 70, 25, 7, True), fill=color)
    _bullets_auto(draw, x, y + 76, _team_items(row or {}, side), width - 10, 165, color, 18, 8, 4, lang)


def _player_notes(draw: ImageDraw.ImageDraw, x: int, y: int, width: int, team: str, prefix: str, color: tuple[int, int, int], row: Any, lang: str) -> None:
    label = _team_label(team, lang)
    draw.text((x, y), label.upper(), font=_fit(label.upper(), width, 21, 7, True), fill=color)
    _bullets_auto(draw, x, y + 32, _injury_items(row, prefix), width, 106, color, 16, 7, 3, lang)


def _metric(draw: ImageDraw.ImageDraw, x: int, y: int, width: int, label: str, value: str, color: tuple[int, int, int], lang: str) -> None:
    label = _tr(label, lang)
    value = _tr(value, lang)
    draw.rectangle((x, y, x + width, y + 94), fill=BLACK, outline=(230, 224, 204), width=1)
    draw.text((x + 7, y + 10), label, font=_fit(label, width - 14, 17, 7, True), fill=(232, 230, 220))
    _txt_auto(draw, x + 7, y + 43, _clean(value, True), width - 14, 38, 36, 7, color, True, 1)


def magazine_metric_cells(odds: str, conf: str, edge: str, ev: str, units: str, risk: str) -> list[tuple[str, str, tuple[int, int, int], int, int]]:
    edge_color = DANGER if str(edge).startswith("-") else GREEN
    ev_color = DANGER if str(ev).startswith("-") else GREEN
    return [("ODDS", odds, CREAM, 345, 98), ("CONFIDENCE", conf, GREEN, 443, 145), ("EDGE", edge, edge_color, 588, 112), ("EV", ev, ev_color, 700, 112), ("UNITS", units, CREAM, 812, 100), ("RISK", risk, GREEN, 912, 148)]


def _headline_boxes(row: Any, language: str = "en") -> dict[str, list[tuple[int, int, int, int]]]:
    lang = _lang(row, language)
    away, home = _teams(row)
    img = Image.new("RGBA", (PAGE_WIDTH, PAGE_HEIGHT), PAPER + (255,))
    draw = ImageDraw.Draw(img, "RGBA")
    return _draw_matchup_headlines(draw, _team_label(away, lang), _team_label(home, lang), _get(row, "sport", "league", default="Sport N/A"), row, lang)


def validate_headline_layout(row: Any, language: str = "en") -> list[str]:
    boxes = _headline_boxes(row, language)
    warnings: list[str] = []
    for name, safe_box in (("away", AWAY_HEADLINE_BOX), ("home", HOME_HEADLINE_BOX)):
        for box in boxes.get(name, []):
            if not _contained(safe_box, box):
                warnings.append(f"{name}:outside_safe_box")
            if not _contained(HEADLINE_AREA, box):
                warnings.append(f"{name}:outside_headline_area")
            if _intersects(box, HERO_IMAGE_BOX):
                warnings.append(f"{name}:hero_overlap")
            if _intersects(box, SEASON_BAR_BOX):
                warnings.append(f"{name}:season_overlap")
            if _intersects(box, METRIC_STRIP_BOX):
                warnings.append(f"{name}:metric_overlap")
    for away_box in boxes.get("away", []):
        for home_box in boxes.get("home", []):
            if _intersects(away_box, home_box):
                warnings.append("headline:away_home_overlap")
    for home_box in boxes.get("home", []):
        if _intersects(home_box, VS_BADGE_BOX):
            warnings.append("home:vs_badge_overlap")
    return sorted(set(warnings))


def validate_magazine_layout_no_overflow(row: Any, language: str = "en") -> list[str]:
    return validate_headline_layout(row, language=language)


def render_full_pick_magazine_page(pick: Any, background_image: Any = None, report_name: str | None = None, page_number: int = 1, total_pages: int = 1, logo_image: Any = None, background_mode: str = "hero_right", logo_mode: str = "header", background_opacity: float = 0.9, logo_opacity: float = 1.0, use_team_logo: bool = True, language: str | None = None) -> Image.Image:
    lang = _lang(pick, language)
    away, home = _teams(pick)
    away_label = _team_label(away, lang)
    home_label = _team_label(home, lang)
    sport = _get(pick, "sport", "league", default="Sport N/A")
    img = _paper(int(sha256(_game(pick).encode()).hexdigest()[:8], 16))
    _hero(img, background_image, background_mode, background_opacity)
    draw = ImageDraw.Draw(img, "RGBA")

    draw.rectangle((18, 18, PAGE_WIDTH - 18, 82), fill=BLACK)
    draw.rectangle((28, 24, 308, 74), fill=RED)
    draw.text((43, 29), "ABA SIGNAL PRO", font=_fit("ABA SIGNAL PRO", 250, 38, 25, True), fill="white")
    daily = _tr(_get(pick, "report_title", default="DAILY SPORTS ANALYSIS"), lang).upper()
    daily_font = _fit(daily, 470, 38, 10, True)
    draw.text((330, 28), _ellipsize_to_width(draw, daily, daily_font, 470), font=daily_font, fill="white")
    draw.rounded_rectangle((840, 24, 1050, 74), radius=5, fill=CREAM, outline=BLACK)
    page_text = _page_label(page_number, total_pages, lang)
    draw.text((862, 32), page_text, font=_fit(page_text, 174, 28, 16, True), fill=BLACK)

    _draw_matchup_headlines(draw, away_label, home_label, sport, pick, lang)

    sy = 456
    draw.rounded_rectangle((20, sy, 1060, sy + 106), radius=13, fill=BLACK, outline=CREAM, width=3)
    trend = _tr("TREND", lang)
    draw.text((50, sy + 16), trend, font=_fit(trend, 190, 25, 14, True), fill=RED)
    pick_text = _tr(_clean(_pick(pick), True), lang).upper()
    _txt_auto(draw, 50, sy + 52, pick_text, 210, 38, 30, 7, CREAM, True, 1)
    _badge(img, draw, home_label, 268, sy + 27, 58, 50, BLUE)

    odds = _fmt(_get(pick, "american_odds", "odds_american", "decimal_price", "odds_at_pick", "best_price", "odds"), "odds")
    conf = _pct(_report_probability(pick))
    edge = _edge(_num(pick, "model_market_edge", "edge"))
    ev = _fmt(_get(pick, "expected_value_per_unit", "profit_expected_value", "expected_value", "ev"), "ev")
    units = _fmt(_get(pick, "target_stake_units", "recommended_stake_units", "suggested_stake_units", "units", default="1.0"), "unit")
    risk = _tr(_clean(_get(pick, "risk", "risk_level", "risk_label", "profit_guard_status", default=NO_VERIFIED), True), lang)
    for label, value, color, x, width in magazine_metric_cells(odds, conf, edge, ev, units, risk):
        _metric(draw, x, sy + 6, width, label, value, color, lang)
    draw.line((1060, sy + 7, 1060, sy + 99), fill=(230, 224, 204), width=1)

    left_x, left_w, right_x, right_w = 20, 320, 352, 708
    rationale = "WHY WE PICKED IT"
    if _get(pick, "model_probability_source").lower() in {"market_baseline_only", "market_baseline"}:
        rationale = "REFERENCIA" if lang == "es" else "MARKET BASELINE"
    _section(draw, left_x, 585, left_w, 300, rationale, RED, lang)
    _bullets_auto(draw, left_x + 24, 655, _why(pick, lang), left_w - 44, 210, RED, 22, 8, 4, lang)
    _section(draw, left_x, 905, left_w, 225, "PRO BETTOR EVIDENCE", BLUE, lang)
    y = 974
    for label, value in (_pairs(pick, lang) or [(_tr("ODDS ROW", lang), "uploaded/cached row")])[:5]:
        label = _tr(label, lang)
        value = _tr(value, lang)
        draw.text((left_x + 24, y), f"{label}:", font=_fit(f"{label}:", 92, 16, 7, True), fill=BLACK)
        _txt_auto(draw, left_x + 122, y, value, left_w - 138, 22, 16, 7, BLACK, True, 1)
        y += 29
    draw.rectangle((left_x + 8, 1088, left_x + left_w - 8, 1120), fill=BLUE)
    evidence = (api_provenance_lines(pick) or [_active_note(pick)])[0]
    _txt_auto(draw, left_x + 22, 1093, _tr(evidence, lang), left_w - 44, 26, 14, 6, CREAM, True, None)

    _section(draw, right_x, 585, right_w, 365, "TEAM SNAPSHOTS", BLUE, lang)
    divider = right_x + right_w // 2
    draw.line((divider, 660, divider, 922), fill=BLACK + (170,), width=1)
    snap_w = right_w // 2 - 52
    _team_snapshot(img, draw, right_x + 24, 675, snap_w, away, RED, lang, pick, "away")
    _team_snapshot(img, draw, divider + 24, 675, snap_w, home, BLUE, lang, pick, "home")

    player_y, player_h = 952, 208
    _section(draw, right_x, player_y, right_w, player_h, "PLAYER / INJURY NOTES", BLUE, lang)
    draw.line((divider, player_y + 66, divider, player_y + player_h - 22), fill=BLACK + (160,), width=1)
    _player_notes(draw, right_x + 24, player_y + 74, snap_w, away, "away", RED, pick, lang)
    _player_notes(draw, divider + 24, player_y + 74, snap_w, home, "home", BLUE, pick, lang)

    low_y, low_h = 1178, 175
    _section(draw, 20, low_y, 320, low_h, "RISK DESK", RED, lang)
    _bullets_auto(draw, 44, low_y + 70, _items(pick, ("why_lose", "risk_reason", "hidden_risk", "risk_notes"), [f"Risk status: {risk}", "Recheck odds before entry.", "Avoid if key news changes"], 3, lang), 272, low_h - 88, RED, 16, 7, 3, lang)
    _section(draw, 354, low_y, 344, low_h, "MATCHUP NOTES", BLUE, lang)
    _bullets_auto(draw, 378, low_y + 70, _matchup_items(pick), 296, low_h - 88, BLUE, 14, 6, 3, lang)
    _section(draw, 712, low_y, 348, low_h, "CHAIN BETTING NOTES", BLUE, lang)
    _bullets_auto(draw, 736, low_y + 70, _items(pick, ("chain_notes", "main_read", "add_on_legs", "parlay_notes"), ["Straight only: research", "Do not combine without official verification", "Wait for better context or price"], 3, lang), 300, low_h - 88, BLUE, 16, 7, 3, lang)

    action = _tr(_clean(_get(pick, "final_decision", "agent_decision", "recommendation", "consumer_action", "recommended_action", default="NO PLAY"), True), lang)
    if _get(pick, "model_probability_source").lower() in {"market_baseline_only", "market_baseline"}:
        action = _tr("NO PLAY", lang)
    explanation = _tr(_get(pick, "final_explanation", "action_reason", "recommendation_reason", "decision_reasons", default="Use only if the line remains playable and key news does not change."), lang)
    if lang == "es" and ("LISTA DE SEGUIMIENTO" in action.upper() or "NO JUGAR" in action.upper() or "nueva información" in explanation or len(explanation) > 56):
        explanation = "Revisar si mejora la línea."
    fy, fb = 1374, 1532
    draw.rounded_rectangle((20, fy, 1060, fb), radius=14, fill=BLACK, outline=RED, width=3)
    draw.rectangle((20, fy, 250, fb), fill=RED)
    draw.text((40, fy + 30), _tr("FINAL", lang), font=_font(30, True), fill=CREAM)
    rec = _tr("RECOMMENDATION", lang)
    draw.text((40, fy + 76), rec, font=_fit(rec, 190, 24, 12, True), fill=CREAM)
    draw.text((284, fy + 18), action.upper(), font=_fit(action.upper(), 340, 66, 18, True), fill=GREEN)
    _txt_auto(draw, 284, fy + 92, pick_text, 360, 34, 46, 8, CREAM, True, 1)
    if lang == "es":
        explanation = "Revisar si mejora la línea."
        _txt_auto(draw, 720, fy + 112, explanation, 300, 32, 15, 8, CREAM, False, 1)
    else:
        _txt_auto(draw, 670, fy + 38, explanation, 340, 82, 20, 8, CREAM, False, None)

    footer_y, footer_b = 1542, 1581
    draw.rectangle((20, footer_y, 1060, footer_b), fill=BLACK)
    footer = _tr(SAFETY_FOOTER, lang)
    font = _fit(footer, PAGE_WIDTH - 190, 16, 10, False)
    draw.text((42, footer_y + 10), _ellipsize_to_width(draw, footer, font, PAGE_WIDTH - 190), font=font, fill=CREAM)
    version = "v10 no-market"
    vfont = _font(14, True)
    vbox = draw.textbbox((0, 0), version, font=vfont)
    draw.text((1048 - (vbox[2] - vbox[0]), footer_y + 10), version, font=vfont, fill=GREEN)
    return img.convert("RGB")


def _png(image: Image.Image) -> bytes:
    out = BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_full_pick_magazine_page_png(pick: Any, background_image: Any = None, report_name: str | None = None, page_number: int = 1, total_pages: int = 1, logo_image: Any = None, background_mode: str = "hero_right", logo_mode: str = "header", background_opacity: float = 0.9, logo_opacity: float = 1.0, use_team_logo: bool = True, language: str | None = None) -> bytes:
    return _png(render_full_pick_magazine_page(pick, background_image, report_name, page_number, total_pages, logo_image, background_mode, logo_mode, background_opacity, logo_opacity, use_team_logo, language))


def render_full_magazine_book_pages(picks: Iterable[Any], background_image: Any = None, report_name: str | None = None, logo_image: Any = None, background_mode: str = "hero_right", logo_mode: str = "header", background_opacity: float = 0.9, logo_opacity: float = 1.0, use_team_logo: bool = True, language: str | None = None) -> list[Image.Image]:
    rows = list(picks) or [{"event": "No Picks", "prediction": "NO PICK"}]
    return [render_full_pick_magazine_page(row, background_image, report_name, i + 1, len(rows), logo_image, background_mode, logo_mode, background_opacity, logo_opacity, use_team_logo, language) for i, row in enumerate(rows)]


def render_full_magazine_book_png(picks: Iterable[Any], background_image: Any = None, report_name: str | None = None, logo_image: Any = None, background_mode: str = "hero_right", logo_mode: str = "header", background_opacity: float = 0.9, logo_opacity: float = 1.0, use_team_logo: bool = True, language: str | None = None) -> bytes:
    pages = render_full_magazine_book_pages(picks, background_image, report_name, logo_image, background_mode, logo_mode, background_opacity, logo_opacity, use_team_logo, language)
    book = Image.new("RGB", (PAGE_WIDTH, PAGE_HEIGHT * len(pages)), PAPER)
    for i, page in enumerate(pages):
        book.paste(page, (0, PAGE_HEIGHT * i))
    return _png(book)


def render_full_magazine_book_pdf(picks: Iterable[Any], background_image: Any = None, report_name: str | None = None, logo_image: Any = None, background_mode: str = "hero_right", logo_mode: str = "header", background_opacity: float = 0.9, logo_opacity: float = 1.0, use_team_logo: bool = True, language: str | None = None) -> bytes:
    pages: list[Image.Image] = []
    for page in render_full_magazine_book_pages(picks, background_image, report_name, logo_image, background_mode, logo_mode, background_opacity, logo_opacity, use_team_logo, language):
        snapshot = BytesIO()
        page.convert("RGB").save(snapshot, format="PNG")
        snapshot.seek(0)
        stable_page = Image.open(snapshot).convert("RGB")
        stable_page.load()
        pages.append(stable_page)
    out = BytesIO()
    pages[0].save(out, format="PDF", save_all=True, append_images=pages[1:], resolution=100.0)
    return out.getvalue()


def _versioned_page_filename(row: Any, index: int) -> str:
    base = pick_full_page_filename(row, index, extension="")
    return sanitize_image_filename(base, NO_MARKET_EXPORT_VERSION, "png")


def render_full_magazine_zip(picks: Iterable[Any], background_image: Any = None, report_name: str | None = None, logo_image: Any = None, background_mode: str = "hero_right", logo_mode: str = "header", background_opacity: float = 0.9, logo_opacity: float = 1.0, use_team_logo: bool = True, language: str | None = None) -> bytes:
    rows = list(picks)
    pages = render_full_magazine_book_pages(rows, background_image, report_name, logo_image, background_mode, logo_mode, background_opacity, logo_opacity, use_team_logo, language)
    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as zip_file:
        zip_file.writestr(f"full_magazine_book_{NO_MARKET_EXPORT_VERSION}.png", render_full_magazine_book_png(rows, background_image, report_name, logo_image, background_mode, logo_mode, background_opacity, logo_opacity, use_team_logo, language))
        zip_file.writestr(f"full_magazine_book_{NO_MARKET_EXPORT_VERSION}.pdf", render_full_magazine_book_pdf(rows, background_image, report_name, logo_image, background_mode, logo_mode, background_opacity, logo_opacity, use_team_logo, language))
        for index, page in enumerate(pages):
            row_index = page.info.get("report_row_index", index // 2)
            row = rows[row_index] if row_index < len(rows) else {"event": "No Picks"}
            zip_file.writestr(_versioned_page_filename(row, index), _png(page))
    return out.getvalue()
