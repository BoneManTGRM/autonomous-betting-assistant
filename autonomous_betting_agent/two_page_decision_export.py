from __future__ import annotations

from dataclasses import dataclass
import json

from .report_display_contract import tr
from .report_product_layer import sport_text
from typing import Any, Mapping

import pandas as pd

from .report_public_quality import (
    NO_VERIFIED_PARLAY,
    build_full_market_label,
    public_diagnostic_banned_terms,
    sanitize_public_text,
)
from .two_page_decision_engine import (
    DATA_UNAVAILABLE,
    NO_BET,
    SAFETY_LANGUAGE,
    TwoPageDecisionBundle,
    build_two_page_decision_engine,
)


@dataclass(frozen=True)
class TwoPageDecisionExport:
    cards: pd.DataFrame
    markdown: str
    diagnostics_csv_text: str
    provider_capability_csv_text: str
    page1: dict[str, Any]
    page2: dict[str, Any]
    provider_capabilities: list[dict[str, Any]]


def _text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"", "none", "nan", "null", "nat"} else text


def _fmt_number(value: Any, digits: int = 3) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return DATA_UNAVAILABLE


def _fmt_percent(value: Any) -> str:
    try:
        return f"{float(value):.1%}"
    except (TypeError, ValueError):
        return DATA_UNAVAILABLE


def _csv(frame: pd.DataFrame | None) -> str:
    if frame is None or frame.empty:
        return "status\nData unavailable\n"
    return frame.to_csv(index=False)


def _public_line(value: Any) -> str:
    cleaned = sanitize_public_text(value)
    return cleaned or DATA_UNAVAILABLE


def _parlay_lines(parlay: Mapping[str, Any], es: bool) -> list[str]:
    n = parlay["leg_count"]
    research = parlay["status"] != "Playable"
    lines = [f"### Parlay de {n} selecciones" if es else f"### {n}-leg parlay"]
    if research:
        lines.append("- Solo análisis. Falta validar la cuota exacta o la probabilidad conjunta." if es
                     else "- Research only. Exact ticket or validated joint probability missing.")
    else:
        lines.append(("- Jugable" if es else "- Playable") + f" · {parlay['sportsbook']} · "
                     f"{parlay['price_timestamp']} → {parlay['expires_at_utc']}")
    risk = parlay["correlation_rating"]
    if es:
        risk = {"same-game correlated": "mismo partido", "shared exposure": "exposición compartida",
                "independent product": "producto independiente", "modeled dependence": "dependencia modelada"}[risk]
    lines.append(f"- {'Dependencia' if es else 'Dependence'} · {risk}")
    for i, (leg, stats) in enumerate(zip(parlay["leg_labels"], parlay["contributions"])):
        label = tr(build_full_market_label(leg), "es" if es else "en")
        weak = (" · Más débil" if es else " · Weakest") if i == parlay["weakest_leg"] else ""
        lines.append(f"- {i + 1}. {_public_line(leg['event'])} · {label} @ {_fmt_number(stats['price'])} "
                     f"· {_public_line(leg['sportsbook'])} · P {_fmt_percent(stats['probability'])} · "
                     f"{'VE directo' if es else 'Single EV'} {_fmt_number(stats['single_ev'])}{weak}")
        if stats["without_probability"] is not None:
            lines.append(f"  {'Sin esta selección, estimación' if es else 'Estimate without this leg'} · "
                         f"P {_fmt_percent(stats['without_probability'])} · {'VE' if es else 'EV'} {_fmt_number(stats['without_ev'])}")
        else:
            lines.append("  Recalcular el modelo al quitar esta selección." if es else
                         "  Removing this leg requires a new joint model.")
    source = (("Estimación" if es else "Estimate") if parlay["estimated_parlay_price"]
              else ("Cuota verificada" if es else "Verified price"))
    lines.append(f"- {source} {_fmt_number(parlay['combined_parlay_odds'])} · "
                 f"{'Implícita' if es else 'Implied'} {_fmt_percent(parlay['parlay_implied_probability'])} · "
                 f"P {_fmt_percent(parlay['combined_model_probability'])} · "
                 f"{'Cuota justa' if es else 'Fair odds'} {_fmt_number(parlay['fair_parlay_odds'])} · "
                 f"{'VE' if es else 'EV'} {_fmt_number(parlay['parlay_EV'])}")
    if parlay.get("uncertainty_adjusted_ev") is not None:
        lines.append(f"- {'VE conservador' if es else 'Conservative EV'} {_fmt_number(parlay['uncertainty_adjusted_ev'])}")
    return lines


def render_two_page_decision_markdown(bundle: TwoPageDecisionBundle, language: str = "en") -> str:
    es = language.lower().startswith("es")
    p = bundle.page1
    second = bundle.page2
    best = next((r for r in bundle.diagnostics if r["unique_pick_key"] == p.get("unique_pick_key")
                 and r["sportsbook"] == p.get("sportsbook") and r["decimal_odds"] == p.get("decimal_odds")), {})
    status = p.get("bet_status", NO_BET)
    labels = {"Playable": "Jugable", "Watchlist": "Solo seguimiento", NO_BET: "Sin apuesta",
              DATA_UNAVAILABLE: "Sin datos", "Live trigger only": "Solo con señal en vivo"}
    lines = [
        "## Decisiones de apuestas" if es else "## Two-Page Betting Decision Engine",
        "### Página 1 — Selección directa" if es else "### Page 1 — Straight Pick Decision",
        f"- Estado · {labels[status]}" if es else f"- Status · {status}",
    ]
    if best:
        lines += [
            f"- {best['event']} · {best['league']} · {best['event_start_utc']}",
            f"- {tr(build_full_market_label(best), 'es' if es else 'en')} · {p['sportsbook']} @ {_fmt_number(p['decimal_odds'])}",
            f"- {'Observación y vencimiento' if es else 'Observation and expiry'} · "
            f"{best['price_timestamp'] or '—'} → {best['expires_at_utc'] or '—'}",
            f"- {'Modelo' if es else 'Model'} {_fmt_percent(p['model_probability'])} · "
            f"{'Implícita' if es else 'Implied'} {_fmt_percent(p['implied_probability'])} · "
            f"{'Ventaja' if es else 'Edge'} {_fmt_percent(p['edge'])}",
            f"- {'Cuota justa' if es else 'Fair odds'} {_fmt_number(p['fair_odds'])} · "
            f"{'VE por unidad' if es else 'EV per unit'} {_fmt_number(p['EV'])}",
            "- Revisar si cambia la línea o la cuota, o si vence la observación." if es else
            "- Recheck if the line or price changes or the quote expires.",
        ]
    else:
        lines.append("- Ninguna selección cumple los controles de precio y valor." if es else f"- {p['summary']}")
    lines += ["", "### Página 2 — Comparación de parlays" if es else "### Page 2 — Parlay comparison"]
    if not second["comparisons"]:
        lines.append("- Sin parlay verificado. Se requieren selecciones compatibles con valor positivo." if es
                     else f"- {NO_VERIFIED_PARLAY} Compatible positive-value selections required.")
    for parlay in second["comparisons"]:
        lines.extend(_parlay_lines(parlay, es))
    lines += ["", "### Cadena secuencial" if es else "### Sequential chain"]
    if second.get("chain_summary"):
        lines.extend(f"- {item}" for item in second["chain_summary"])
    else:
        lines.append("- Sin secuencia especificada. Reevaluar las cuotas tras cada liquidación." if es else
                     "- No sequence specified. Recheck prices after each settlement.")
    lines += ["", "### Cobertura del proveedor" if es else "### Provider Capability Audit"]
    for en, mx, key in (("Prop opportunity", "Mercado individual", "best_prop_opportunity"),
                        ("Qualification", "Clasificación", "team_qualification_advancement"),
                        ("Live trigger", "Señal en vivo", "best_live_flash_bet_trigger")):
        value = second[key]
        lines.append(f"- {mx} · {labels.get(value, 'Sin datos en vivo')}" if es else f"- {en} · {value}")
    for cap in bundle.provider_capabilities:
        available = []
        for en, mx, key in (("pregame", "previo al partido", "pregame_odds_available"),
                            ("live", "en vivo", "live_odds_available"),
                            ("book prices", "cuotas por casa", "sportsbook_level_odds_available")):
            if cap[key]:
                available.append(mx if es else en)
        lines.append(f"- {_public_line(sport_text(cap['sport'], language))} · {', '.join(available) or '—'}")
    lines += ["", "Apostar implica riesgo. Los parlays tienen mayor varianza que las apuestas directas. No hay garantías."
              if es else SAFETY_LANGUAGE]
    rendered = "\n".join(lines).strip()
    for banned in public_diagnostic_banned_terms():
        rendered = rendered.replace(banned, "")
    return rendered


def build_two_page_decision_export(cards: pd.DataFrame, language: str = "en", *, chain_rows=None) -> TwoPageDecisionExport:
    source = cards.copy(deep=True) if isinstance(cards, pd.DataFrame) else pd.DataFrame(cards)
    bundle = build_two_page_decision_engine(source)
    if chain_rows is not None:
        from .chain_analysis import chain_summary
        bundle.page2["chain_summary"] = chain_summary(chain_rows, language)
    # Use the same decision snapshot in machine-readable and rendered outputs.
    cards_with_decisions = source.copy()
    for key in bundle.diagnostics_frame.columns:
        cards_with_decisions[f"two_page_{key}"] = bundle.diagnostics_frame[key].values
    cards_with_decisions["parlay_decision_version"] = bundle.page2["decision_version"]
    cards_with_decisions["parlay_comparisons_json"] = json.dumps(bundle.page2["comparisons"], ensure_ascii=False)
    if chain_rows is not None:
        cards_with_decisions["chain_summary_json"] = json.dumps(bundle.page2["chain_summary"], ensure_ascii=False)
    return TwoPageDecisionExport(
        cards=cards_with_decisions,
        markdown=render_two_page_decision_markdown(bundle, language),
        diagnostics_csv_text=_csv(bundle.diagnostics_frame if isinstance(bundle.diagnostics_frame, pd.DataFrame) else pd.DataFrame(bundle.diagnostics)),
        provider_capability_csv_text=_csv(bundle.provider_capabilities_frame if isinstance(bundle.provider_capabilities_frame, pd.DataFrame) else pd.DataFrame(bundle.provider_capabilities)),
        page1=bundle.page1,
        page2=bundle.page2,
        provider_capabilities=bundle.provider_capabilities,
    )
