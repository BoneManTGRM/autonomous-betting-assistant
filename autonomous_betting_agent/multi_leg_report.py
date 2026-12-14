from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from .market_quote import market_name
from .parlay_engine import (
    PLAYABLE, decimal_price, event_key, model_probability, search_parlays,
)

BAD = {"", "nan", "none", "null", "n/a", "na", "--"}


def row(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "to_dict"):
        data = value.to_dict()
        return data if isinstance(data, Mapping) else {}
    return getattr(value, "__dict__", {}) or {}


def text(data: Mapping[str, Any], *keys: str, default: str = "") -> str:
    for key in keys:
        value = data.get(key)
        if value is not None and str(value).strip().lower() not in BAD:
            return str(value).strip()
    return default


def market(data: Mapping[str, Any], language: str) -> str:
    kind = market_name(text(data, "market_type", "bet_type", "market"))
    labels = {
        "moneyline": ("Moneyline", "Ganador"), "spread": ("Spread", "Hándicap"),
        "player_prop": ("Player prop", "Estadística de jugador"), "team_total": ("Team total", "Total de equipo"),
        "run_line": ("Run line", "Línea de carreras"), "total": ("Over/Under", "Más/Menos"),
    }
    if kind in labels:
        return labels[kind][int(language == "es")]
    blob = f"{kind} {text(data, 'selection', 'pick', 'prediction', 'public_pick')}".lower().replace("_", " ")
    if "corner" in blob or "córner" in blob:
        return "Córners" if language == "es" else "Corners"
    if "btts" in blob or "both teams" in blob or "ambos" in blob:
        return "Ambos equipos anotan" if language == "es" else "Both Teams To Score"
    if "double chance" in blob or "doble oportunidad" in blob:
        return "Doble oportunidad" if language == "es" else "Double Chance"
    if "team total" in blob or "total de equipo" in blob:
        return "Total de equipo" if language == "es" else "Team Total"
    if "over" in blob or "under" in blob or "más de" in blob or "menos de" in blob:
        return "Más/Menos" if language == "es" else "Over/Under"
    if "home" in blob or "away" in blob or "local" in blob or "visitante" in blob:
        return "Local/Visitante" if language == "es" else "Home/Away"
    return text(data, "market_type", "bet_type", "market", default="Mercado" if language == "es" else "Market")


def build(rows: Iterable[Any], *, sizes=(2, 3, 4, 5), now=None, tickets=(), joints=()) -> dict[str, Any] | None:
    """Render the best review, preserving the distinction between estimates and verified tickets."""
    reviews = search_parlays((row(item) for item in rows), sizes=sizes, now=now, tickets=tickets, joints=joints, limit=1)
    if not reviews:
        return None
    best = reviews[0]
    count = len(best["items"])
    return dict(best, lane=f"{count}_leg")


def no_combo_items(language: str = "en", limit: int = 3) -> list[str]:
    if language == "es":
        return ["No se recomienda parlay", "Sin combinación compatible con valor positivo.", "Verifica las cuotas y la dependencia."][:limit]
    return ["No parlay recommended", "No compatible positive-value ticket.", "Check prices and dependence."][:limit]


def _fmt_price(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _leg_label(item: Mapping[str, Any], language: str) -> str:
    event = text(item, "event", "public_event", "matchup", "event_name", default=event_key(item))
    choice = text(item, "selection", "pick", "prediction", "public_pick")
    line = text(item, "line")
    if line and line not in choice:
        choice += f" {line}"
    if language == "es":
        for word, translated in (("Over", "Más de"), ("Under", "Menos de"), ("Home", "Local"), ("Away", "Visitante")):
            choice = re.sub(rf"\b{word}\b", translated, choice, flags=re.I)
    return f"{event} · {choice} ({market(item, language)}) @ {_fmt_price(item['_ml_price'])}"


def _summary_line(built: Mapping[str, Any], language: str) -> str:
    es = language == "es"
    if built["estimated_price"]:
        price_label = "Cuota combinada estimada" if es else "Combined odds estimate"
    else:
        price_label = "Cuota combinada" if es else "Combined odds"
    prob_label = "Probabilidad estimada" if es else "Estimated probability"
    price = _fmt_price(built["price"]) if built["price"] else "—"
    value = f"{built['estimated_ev']:+.2%}" if built["estimated_ev"] is not None else "—"
    return f"{price_label} {price} · {prob_label} {built['confidence']:.2%} · {'VE' if es else 'EV'} {value}"


def format_items(rows: Iterable[Any], language: str = "en", limit: int = 3, **options) -> list[str]:
    language = "es" if language.lower().startswith("es") else "en"
    if limit <= 0:
        return []
    built = build(rows, **options)
    if not built:
        return no_combo_items(language, limit)
    legs = [_leg_label(item, language) for item in built["items"]]
    if built["status"] == PLAYABLE:
        status = "Jugable" if language == "es" else "Playable"
    else:
        status = "Solo investigación" if language == "es" else "Research only"
    title = (f"{status} · Parlay de {len(legs)} selecciones" if language == "es"
             else f"{status} · {len(legs)}-leg parlay")
    summary = _summary_line(built, language)
    if limit >= len(legs) + 2:
        return [title, *legs, summary]
    joined = " + ".join(legs)
    if limit == 1:
        return [f"{title} · {joined} · {summary}"]
    if limit == 2:
        return [f"{title} · {joined}", summary]
    return [title, joined, summary]


def attach_multi_leg_review(rows: Iterable[Any], language: str = "en") -> list[dict[str, Any]]:
    source = [dict(row(item)) for item in rows]
    if not source:
        return []
    joined = "|".join(format_items(source, language, 3))
    return [dict(item, combo_magazine_items=joined, parlay_magazine_items=joined) for item in source]
