"""Offline presentation of one recipient's rechecked offers, in HTML and text."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from typing import Any, Mapping, Sequence

from .market_quote import HANDICAP, MAX_AGE, selection_key, utc_time
from .report_product_layer import sport_text
from .subscriber_intelligence import BET, WAIT, WATCH


# Never echo free-form diagnostic strings, blocked events or ledger details.
_REASONS = {
    "expired": ("Expired quote or event started", "Cuota vencida o evento iniciado"),
    "profile": ("Profile filters", "Filtros del perfil"),
    "limit": ("Account limits or recorded activity", "Límites del perfil o actividad registrada"),
    "duplicate": ("Other offer for the same event", "Otra oferta para el mismo evento"),
    "price": ("Price below the required minimum", "Cuota inferior al mínimo"),
    "estimate": ("Missing independent estimate", "Falta una estimación independiente"),
    "watch": ("Observation only", "Solo seguimiento"),
    "review": ("Offer needs verification", "Falta verificar la oferta"),
}


def _excluded(row: Mapping[str, Any], now: datetime) -> str:
    action = row.get("personal_action")
    reason = str(row.get("filter_reason") or "")
    if row.get("market_type") == "parlay":
        if not row.get("reviewed_ticket"):
            return "review"
        if action == BET and (row.get("estimated_price") is not False
                              or not (row.get("ticket_probability_lower") or 0) > 0
                              or not (row.get("conservative_ev") or 0) > 0):
            return "review"
        if (expiry := utc_time(row.get("expires_at_utc"))) and now >= expiry:
            return "expired"
    if action != BET:
        if reason in {"sport not preferred", "sportsbook unavailable to subscriber", "bet type not preferred",
                      "subscriber avoid-list match", "risk level not allowed"} or reason.startswith("parlay only"):
            return "profile"
        if reason in {"max daily bet limit", "stake limit reached", "subscriber bankroll exhausted",
                      "event already in ledger", "pending stake missing"}:
            return "limit"
        if reason in {"another selection for this event ranked higher", "better or equivalent subscriber quote"}:
            return "duplicate"
        if "independent sports model probability required" in reason:
            return "estimate"
        if action == WAIT and "price below minimum" in str(row.get("why_not") or ""):
            return "price"
        if action in (WATCH, WAIT):
            return "watch"
    observed = utc_time(row.get("price_timestamp"))
    start = utc_time(row.get("event_start_utc"))
    expiry = utc_time(row.get("expires_at_utc"))
    if (start and now >= start) or (expiry and now >= expiry) or (observed and now - observed >= MAX_AGE):
        return "expired"
    if (action != BET or not observed or not start or not expiry or not observed <= now < expiry <= start
            or expiry - observed > MAX_AGE):
        return "review"
    return ""


def _review(rows: Sequence[Mapping[str, Any]], es: bool) -> tuple[list[Mapping[str, Any]], list[str]]:
    """Check the complete snapshot at one instant, even if the package has sat idle."""
    now = datetime.now(timezone.utc)
    picks, counts = [], Counter()
    for row in rows:
        reason = _excluded(row, now)
        if reason:
            counts[reason] += 1
        else:
            picks.append(row)
    notes = [f"{_REASONS[reason][es]} · {n}" for reason, n in counts.most_common()]
    return sorted(picks, key=lambda row: row["ev"], reverse=True), notes


def current_picks(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return _review(rows, False)[0]


_MARKETS = {
    "moneyline": ("Moneyline", "Ganador"),
    "spread": ("Spread", "Hándicap"),
    "run_line": ("Run line", "Línea de carreras"),
    "team_total": ("Team total", "Total del equipo"),
    "total": ("Game total", "Total del partido"),
    "player_prop": ("Player prop", "Mercado de jugador"),
}
_PREFIX = {
    "moneyline": r"money ?line|ml|ganador",
    "spread": r"point spread|spread|h[áa]ndicap",
    "run_line": r"run ?line|puck line|línea de carreras?",
}


def _amount(value: float) -> str:
    # Preserve the quoted price, threshold and amount even beyond six significant digits.
    return format(Decimal(str(value)), "f").removesuffix(".0")


def selection_label(row: Mapping[str, Any], es: bool) -> str:
    """Use the contract's exact line once, whether supplied in text or as a column."""
    kind = row["market_type"]
    if kind == "parlay":
        return "Parlay · " + row["selection_es" if es else "selection"]
    parts = [_MARKETS[kind][es]]
    if kind in _PREFIX:
        name = row["selection"].translate(str.maketrans("−–—", "---"))
        name = re.sub(rf"^(?:{_PREFIX[kind]})\b[ :]*", "", name, flags=re.I)
        participant = re.sub(r"\(\s*\)|\[\s*\]", "", HANDICAP.sub("", name)).strip()
        parts.append(row.get("team") or participant)
        if kind != "moneyline":
            line = row["line"]
            parts.append(("+" if line > 0 else "") + _amount(line))
    else:
        if row.get("team"):
            parts.append(row["team"])
        if kind == "player_prop":
            parts.extend([row["player"], row["prop_name"]])
        side = selection_key(row)
        # Include the book's side name as well as the Spanish term.
        if es:
            side = {"Over": "Más de / Over", "Under": "Menos de / Under"}[side]
        parts.extend([side, _amount(row["line"])])
    return " · ".join(parts)


def ticket_leg_label(leg: Mapping[str, Any], effect: Mapping[str, Any], es: bool) -> str:
    """Build one sealed public leg from validated fields, never from operator notes."""
    start, observed, expires = (utc_time(leg[key]) for key in
                                ("event_start_utc", "price_timestamp", "expires_at_utc"))
    label = selection_label(leg, es)
    missing = "competencia no disponible" if es else "competition unavailable"
    event = f"{leg['event']} · {leg['league'] or missing} · {start:%Y-%m-%d %H:%M:%S} UTC"
    value = (f"{label} @ {_amount(leg['decimal_odds'])} · P {_probability(effect['probability'])} · "
             f"{'VE individual' if es else 'Single EV'} {effect['single_ev']:+.2%}")
    # Full dates at midnight boundaries avoid implying a reversed price window.
    date = "%Y-%m-%d %H:%M:%S" if expires.date() != observed.date() else "%H:%M:%S"
    timing = (f"{'Observada' if es else 'Observed'} {observed:%Y-%m-%d %H:%M:%S} UTC · "
              f"{'Vence' if es else 'Expires'} {expires.strftime(date)} UTC")
    # The outer separator encodes the leg count. A team name cannot add a leg.
    return f"{event} · {value} · {timing}".replace("|", "¦")


def _ticket_legs(row, es):
    return [f"{index}. {leg}" for index, leg in
            enumerate(row["selection_es" if es else "selection"].split(" | "), 1)]


def _headline(row, es):
    if row["market_type"] != "parlay":
        return row["event"]
    count = len(_ticket_legs(row, es))
    return f"Parlay de {count} selecciones" if es else f"{count}-leg parlay"


def risk_label(row: Mapping[str, Any], es: bool) -> str:
    risk = str(row.get("risk_label") or "—")
    if es:
        return {"low": "bajo", "medium": "medio", "high": "alto"}.get(risk.lower(), risk)
    return risk


def _source(row: Mapping[str, Any], es: bool) -> str:
    method = str(row.get("verification_method", "")).lower()
    if row["market_type"] == "parlay":
        source = _ticket_source(row, es)
    elif method in {"manual", "operator", "manual_entry", "manual_verified"}:
        source = "Cuota manual" if es else "Manual quote"
    elif method == "automated_provider":
        source = "Cuota de proveedor" if es else "Provider quote"
    else:
        source = "Cuota registrada" if es else "Recorded quote"
    sport = sport_text(row.get("sport"), "es" if es else "en")
    return " · ".join(part for part in (sport, row.get("league"), row["sportsbook"], source) if part)


def _probability(value: float) -> str:
    # A rounded display must not turn a small chance into impossibility or certainty.
    if 0 < value < .001:
        return "<0.1%"
    if .999 < value < 1:
        return ">99.9%"
    return f"{value:.1%}"


def _metrics(row: Mapping[str, Any], es: bool) -> list[tuple[str, str]]:
    """Show the estimate that drives EV, alongside the original when it differs."""
    raw = row["model_probability"]
    used = row.get("calibrated_probability") or raw
    implied = row["implied_probability"]
    gap = row.get("edge", used - implied)
    fields = [
        ("Cuota decimal" if es else "Decimal odds", _amount(row["decimal_odds"])),
        ("Cuota mínima" if es else "Minimum odds", _amount(row["minimum_playable_odds"])),
        ("Monto sugerido" if es else "Suggested stake", _amount(row["recommended_stake"])),
        ("Valor esperado" if es else "Expected value", f'{row["ev"]:+.1%}'),
        ("Modelo original" if es else "Original model", _probability(raw)),
    ]
    if row["market_type"] == "parlay":
        fields[-1] = ("Prob. conjunta" if es else "Joint probability", _probability(used))
    if used != raw:
        fields.append(("Estimación ajustada" if es else "Adjusted estimate", _probability(used)))
    fields.extend([
        ("Prob. implícita" if es else "Implied probability", _probability(implied)),
        ("Diferencia" if es else "Model gap", f"{gap * 100:+.1f} pp"),
    ])
    fields.extend([
        ("Cuota justa" if es else "Fair odds", f"{1 / used:.4f}"),
        ("Cambio de VE por +0.10" if es else "EV change per +0.10", f"{used * .1:+.2%}"),
    ])
    if row.get("conservative_ev") is not None:
        fields.append(("VE conservador" if es else "Conservative EV", f'{row["conservative_ev"]:+.2%}'))
    return fields


def _times(row: Mapping[str, Any], es: bool) -> list[tuple[str, str]]:
    return [
        (("Primer evento" if es else "First event starts") if row["market_type"] == "parlay"
         else ("Inicio" if es else "Event starts"), row["event_start_utc"]),
        ("Cuota observada" if es else "Price observed", row["price_timestamp"]),
        ("Vence" if es else "Expires", row["expires_at_utc"]),
    ]


def _notes(es: bool, picks: bool) -> list[str]:
    notes = []
    if picks:
        notes.extend([
            ("Vuelve a evaluar si cambia la cuota o la línea. Descarta la selección por debajo del mínimo, "
             "al vencer el plazo o al iniciar el evento."
             if es else "Recheck any price or line change. The selection no longer qualifies below the minimum odds, "
             "at expiry or once the event starts."),
            ("La diferencia en puntos porcentuales (pp) compara la estimación con la probabilidad implícita. "
             "El valor esperado y la diferencia usan la estimación ajustada cuando aparece."
             if es else "The gap in percentage points (pp) compares the estimate with the implied probability. "
             "Expected value and gap use the adjusted estimate when shown."),
            ("El cálculo supone victoria o derrota y omite las comisiones. El riesgo se basa en reglas internas. "
             "Los montos están en las unidades del perfil."
             if es else "The calculation assumes a win or loss and excludes fees. Risk labels reflect screening rules. "
             "Stakes use the units in your profile."),
        ])
    notes.append("Análisis informativo. No hay apuestas automáticas ni ganancias garantizadas."
                 if es else "Research preview. No automatic wagering or guaranteed returns.")
    notes.append("Validación histórica · Este informe no acredita resultados futuros. No se verificaron cambios de cuota, lesiones ni alineaciones."
                 if es else "Historical validation · This report does not establish future performance. Price movement, injuries and lineups were not verified.")
    return notes


def _ticket_source(row, es):
    if row.get("estimated_price"):
        return "Cuota estimada" if es else "Estimated price"
    return {
        "manual_verified": ("Exact manual quote", "Cuota exacta manual"),
        "provider": ("Exact provider quote", "Cuota exacta del proveedor"),
    }.get(row.get("ticket_price_source"), ("Exact quote", "Cuota exacta"))[es]


def _research_reason(row, es):
    missing = []
    if row.get("estimated_price"):
        missing.append("cuota exacta vigente" if es else "current exact ticket quote")
    if row.get("ticket_probability_lower") is None:
        missing.append("modelo conjunto validado con incertidumbre" if es else "validated joint model with uncertainty")
    if not missing:
        return "Revisión pendiente." if es else "Review pending."
    return (("Falta " if len(missing) == 1 else "Faltan ") + " y ".join(missing) if es
            else "Missing " + " and ".join(missing)) + "."


def _ticket_notes(rows, es):
    now = datetime.now(timezone.utc)
    for row in rows:
        if not row.get("reviewed_ticket") or row.get("market_type") != "parlay":
            continue
        research = row.get("personal_action") != BET
        if research and (row.get("personal_action") != WATCH or row.get("filter_reason") != "unverified combination"):
            continue
        # An estimate may be shown as research only while its source legs
        # remain current. Never simulate BET to bypass the ticket gate.
        if research:
            observed, start, expiry = (utc_time(row.get(k)) for k in
                                       ("price_timestamp", "event_start_utc", "expires_at_utc"))
            if not (observed and start and expiry and observed <= now < expiry <= start
                    and expiry - observed <= MAX_AGE):
                continue
        elif _excluded(row, now):
            continue
        if research:
            yield (_headline(row, es) + " · " + ("Solo análisis · Monto 0. " if es else "Research only · Stake 0. ")
                   + _research_reason(row, es))
            yield f'{row["sportsbook"]} · {row["league"] or row["sport"]} · {_ticket_source(row, es)}'
            yield from _ticket_legs(row, es)
            label = (("Primera observación" if es else "Earliest leg observation") if row["estimated_price"]
                     else ("Cuota observada" if es else "Price observed"))
            yield (f'{label} {row["price_timestamp"]} · '
                   f'{"Análisis válido hasta" if es else "Review expires"} {row["expires_at_utc"]}')
            yield (f'{"Cuota" if es else "Odds"} {_amount(row["decimal_odds"])} · '
                   f'P {row["confidence"]:.2%} · {"VE" if es else "EV"} {row["ev"]:+.2%}')
            yield (f'{"Cuota justa" if es else "Fair odds"} {1 / row["confidence"]:.4f} · '
                   f'{"Prob. implícita" if es else "Implied probability"} {row["implied_probability"]:.2%}')
            yield (f'{"Ventaja" if es else "Model gap"} {row["edge"] * 100:+.2f} pp · '
                   f'{"Cambio de VE por +0.10" if es else "EV change per +0.10"} {row["confidence"] * .1:+.2%}')
        if row.get("ticket_dependence") == "independent product":
            yield ("El cálculo supone independencia. Si existe dependencia, descarta el cálculo."
                   if es else "The calculation assumes independence. Discard it if the events are dependent.")
        elif row.get("ticket_dependence"):
            yield ("El cálculo usa una probabilidad conjunta condicional." if es
                   else "The calculation uses a conditional joint model.")
        else:
            yield ("Dependencia sin verificar." if es else "Dependence unverified.")
        lower = row.get("ticket_probability_lower")
        if lower is None:
            yield ("Límite inferior y VE conservador no disponibles." if es
                   else "Lower bound and conservative EV unavailable.")
        else:
            yield (f'{"Límite inferior de probabilidad" if es else "Joint probability lower bound"} {_probability(lower)} · '
                   f'{"VE conservador" if es else "Conservative EV"} {row["conservative_ev"]:+.2%}')
        if row.get("weakest_leg") is not None:
            basis = ("por VE al retirarla" if es else "by removal EV") if row.get("weakest_basis") == "removal" else (
                "por VE individual" if es else "by single EV")
            yield ("Selección más débil" if es else "Weakest leg") + f' {basis} · #{row["weakest_leg"]+1}'
            if row.get("without_ev") is not None and row.get("ticket_without_probability") is not None:
                source = (("Cuota estimada" if es else "Estimated odds") if row.get("ticket_without_estimated")
                          else ("Cuota" if es else "Odds"))
                yield (f'{"Sin esa selección" if es else "Without that leg"} · '
                       f'{source} {_amount(row["ticket_without_price"])} · P {_probability(row["ticket_without_probability"])} · '
                       f'{"VE" if es else "EV"} {row["without_ev"]:+.2%}')
            else:
                yield ("Sin esa selección se requiere una nueva cuota o probabilidad conjunta." if es
                       else "Removing this leg requires a new price or joint probability.")
        yield ("Vuelve a verificar si cambia cualquier cuota, línea o selección." if es
               else "Recheck every leg if a price, line or selection changes.")


def _verdict(row, es):
    if row["market_type"] == "parlay":
        return ("Parlay apto · El valor esperado sigue siendo positivo con el límite inferior del modelo conjunto."
                if es else "Qualified parlay · Expected value remains positive at the joint model’s lower bound.")
    return ("Selección apta · La estimación supera la probabilidad implícita y la cuota cumple el mínimo. "
            "Falta un intervalo de incertidumbre para esta selección."
            if es else "Qualified selection · The forecast exceeds the implied probability and the price meets the minimum. "
            "An uncertainty interval is unavailable for this selection.")


def recipient_csv(rows, es):
    """Expose the same current contracts as the print view. Summarize other rows without identifying them."""
    from .subscriber_intelligence import csv_from_rows
    picks, exclusions = _review(rows, es)
    output = []
    for row in picks:
        used = row.get("calibrated_probability") or row["model_probability"]
        output.append({
            "Decisión" if es else "Decision": "APTA" if es else BET,
            "Evento" if es else "Event": row["event"],
            "Competencia" if es else "Competition": row.get("league"),
            "Selección" if es else "Selection": selection_label(row, es),
            "Fuente" if es else "Source": _source(row, es),
            **dict(_times(row, es)),
            "Cuota" if es else "Odds": row["decimal_odds"],
            "Mínimo" if es else "Minimum": row["minimum_playable_odds"],
            "Modelo" if es else "Model": row["model_probability"],
            "Probabilidad usada" if es else "Probability used": used,
            "Implícita" if es else "Implied": row["implied_probability"],
            "Cuota justa" if es else "Fair odds": 1 / used,
            "Ventaja" if es else "Edge": row["edge"],
            "VE" if es else "EV": row["ev"],
            "Cambio de VE por +0.10" if es else "EV change per +0.10": used * .1,
            "VE conservador" if es else "Conservative EV": row.get("conservative_ev"),
            "Riesgo" if es else "Risk": risk_label(row, es),
            "Monto" if es else "Stake": row["recommended_stake"],
            "Motivo" if es else "Reason": _verdict(row, es),
        })
    if not output:
        output.append({"Decisión" if es else "Decision": "SIN APUESTA" if es else "NO BET",
                       "Monto" if es else "Stake": 0})
    output[0]["Ofertas excluidas" if es else "Excluded offers"] = " | ".join(exclusions)
    output[0]["Análisis de parlay" if es else "Parlay analysis"] = " | ".join(_ticket_notes(rows, es))
    return csv_from_rows(output)


def render_text(name: str, subscriber_id: str, generated: str, rows: Sequence[Mapping[str, Any]], es: bool) -> str:
    picks, excluded = _review(rows, es)
    lines = ["ABA Signal Pro  ·  " + ("Vista previa" if es else "Preview"), f"{name}  ({subscriber_id})", generated, ""]
    if not picks:
        lines.append("SIN APUESTA · Ninguna selección cumple todos los criterios actuales."
                     if es else "NO BET · No selection meets all current criteria.")
    for index, row in enumerate(picks, 1):
        lines.extend([
            f'{index}. {_headline(row, es)}',
            *(_ticket_legs(row, es) if row["market_type"] == "parlay" else [selection_label(row, es)]),
            f'{_source(row, es)}  ·  {"Riesgo" if es else "Risk"} {risk_label(row, es)}',
        ])
        fields = _metrics(row, es)
        for i in range(0, len(fields), 2):
            lines.append("  ·  ".join(f"{label} {value}" for label, value in fields[i:i+2]))
        lines.extend(f"{label} {stamp}" for label, stamp in _times(row, es))
        lines.extend([_verdict(row, es), ""])
    lines.extend(_ticket_notes(rows, es))
    if excluded:
        lines.extend(["Ofertas excluidas" if es else "Excluded offers", *excluded, ""])
    lines.append("Las cuotas no se actualizan en este archivo." if es else "Prices do not update in this file.")
    lines.extend(_notes(es, bool(picks)))
    return "\n".join(lines)


_STYLE = """
* { box-sizing:border-box }
body { margin:0; background:#f1f5f6; color:#142d40; font:1rem/1.45 system-ui,sans-serif;
       font-variant-numeric:tabular-nums; overflow-wrap:anywhere }
main { max-width:48rem; padding:clamp(1rem,5vw,2.5rem); margin:auto }
header { border-top:4px solid #006756; padding-top:1rem; margin-bottom:1.25rem }
.brand, .head, .row { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:baseline; gap:.2rem .75rem }
.brand { color:#006756; font-weight:750; letter-spacing:.04em }
.tag { font-size:.75rem; text-transform:uppercase; letter-spacing:.12em; font-weight:700 }
h1 { font:normal clamp(2rem,6vw,2.8rem)/1.12 Georgia,serif; margin:1.2rem 0 .35rem }
h2 { margin:0; font-size:1.2rem; line-height:1.25 }
p, dl, dd { margin:0 }
.meta, dt, footer, aside { font-size:.875rem; color:#455e6b }
article { background:white; border:1px solid #c2d0d6; border-radius:1rem; margin-bottom:1rem;
          padding:clamp(1rem,4vw,1.6rem); break-inside:avoid }
.head { font-size:.85rem; color:#455e6b; margin-bottom:.6rem }
.selection { margin:.3rem 0 1rem; color:#006756; font-weight:650 }
dl { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:.95rem .75rem;
     border-top:1px solid #d5dfe3; padding:1rem 0 }
dd { font-weight:650; font-size:1.1rem }
.precise { grid-column:span 2 }
.row { padding:.55rem 0; font-size:.875rem; border-top:1px solid #d5dfe3 }
.expiry { font-weight:700; color:#8b3c02; padding-bottom:0 }
.verdict { margin-top:.9rem; color:#455e6b; font-size:.925rem }
.ticket h2 { color:#006756; margin-bottom:.6rem }
.ticket p { font-size:.95rem; line-height:1.5 }
.ticket p, .leg { break-inside:avoid }
.leg { border-top:1px solid #d5dfe3; padding-top:.45rem; font-size:.925rem; line-height:1.5 }
.leg + dl { margin-top:.75rem }
.head > *, .row > * { min-width:0 }
.ticket h2 { break-after:avoid }
aside { margin:1rem 0; break-inside:avoid }
aside ul { margin:.4rem 0; padding-left:1rem }
footer { border-top:1px solid #c2d0d6; padding-top:1rem; break-inside:avoid }
footer p + p, article p + p { margin-top:.4rem }
@media (max-width:34rem) { dl { grid-template-columns:repeat(2,minmax(0,1fr)) } }
@media print {
  @page { margin:14mm }
  body { background:white; font-size:11pt }
  main { max-width:none; padding:0 }
  header { break-after:avoid; margin-bottom:.6rem; padding-top:.5rem }
  h1 { font-size:1.75rem; margin:.4rem 0 .1rem }
  h2 { font-size:1rem }
  article { padding:8pt; margin-bottom:6pt; border-radius:0 }
  .row { padding:.2rem 0 }
  .verdict { margin-top:.45rem }
  aside { margin:.6rem 0 }
  footer { padding-top:.5rem }
  dt, footer, aside, .head, .verdict, .meta, .row { font-size:9pt; line-height:1.3 }
  dd { font-size:.9rem }
  .ticket { break-inside:auto }
  .ticket p, article p.leg { font-size:9pt; line-height:1.35; orphans:2; widows:2 }
  dl { grid-template-columns:repeat(4,minmax(0,1fr)); padding:.5rem 0; gap:.45rem .5rem }
}
"""


def _time(value: str) -> str:
    stamp = utc_time(value)
    if not stamp:
        raise ValueError("Invalid report time")
    return f'<time datetime="{stamp.isoformat()}">{stamp:%Y-%m-%d %H:%M:%S} UTC</time>'


def _card(row: Mapping[str, Any], index: int, es: bool) -> str:
    metrics = "".join(
        f'<div class="{"precise" if len(value) > 12 else "metric"}"><dt>{label}</dt><dd>{escape(value)}</dd></div>'
        for label, value in _metrics(row, es)
    )
    times = "".join(f'<div class="row{cls}">{label} {_time(stamp)}</div>'
                    for (label, stamp), cls in zip(_times(row, es), ("", "", " expiry")))
    if row["market_type"] == "parlay":
        selection = "".join(f'<p class="leg"><bdi>{escape(leg)}</bdi></p>' for leg in _ticket_legs(row, es))
    else:
        selection = f'<p class="selection"><bdi>{escape(selection_label(row, es))}</bdi></p>'
    return f"""<article>
<div class="head"><bdi>{index:02} / {escape(_source(row, es))}</bdi>
<span>{"Riesgo" if es else "Risk"} · {escape(risk_label(row, es).capitalize())}</span></div>
<h2><bdi>{escape(_headline(row, es))}</bdi></h2>
{selection}
<dl>{metrics}</dl>
{times}
<p class="verdict">{escape(_verdict(row, es))}</p>
</article>"""


def render_html(name: str, subscriber_id: str, generated: str, rows: Sequence[Mapping[str, Any]], es: bool) -> str:
    """Render only the selected recipient's public fields, without script or external assets."""
    picks, excluded = _review(rows, es)
    cards = "".join(_card(row, i, es) for i, row in enumerate(picks, 1))
    if not picks:
        cards = ("<article><h2>SIN APUESTA</h2><p>Ninguna selección cumple todos los criterios actuales.</p></article>"
                 if es else "<article><h2>NO BET</h2><p>No selection meets all current criteria.</p></article>")
    ticket = list(_ticket_notes(rows, es))
    if ticket:
        details = "".join(f'<p class="leg">{escape(line)}</p>' if re.match(r"^\d+\. ", line)
                          else f"<p>{escape(line)}</p>" for line in ticket)
        cards += f'<article class="ticket"><h2>{"Análisis de parlay" if es else "Parlay analysis"}</h2>{details}</article>'
    if excluded:
        items = "".join(f"<li>{escape(item)}</li>" for item in excluded)
        cards += f'<aside><strong>{"Ofertas excluidas" if es else "Excluded offers"}</strong><ul>{items}</ul></aside>'
    notes = "".join(f"<p>{escape(note)}</p>" for note in _notes(es, bool(picks)))
    title = "Informe de mercados" if es else "Market brief"
    return f"""<!doctype html>
<html lang="{'es-MX' if es else 'en'}">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="format-detection" content="telephone=no">
<title>{title} · ABA Signal Pro</title>
<style>{_STYLE}</style>
</head>
<body>
<main>
<header>
<div class="brand">ABA Signal Pro <span class="tag">{"Vista previa" if es else "Preview"}</span></div>
<h1>{title}</h1>
<p><bdi>{escape(name)}</bdi> (<bdi>{escape(subscriber_id)}</bdi>)</p>
<p class="meta">{"Generado" if es else "Prepared"} · {_time(generated)}</p>
</header>
{cards}
<footer>
<p><strong>{"Las cuotas no se actualizan en este archivo." if es else "Prices do not update in this file."}</strong>
</p>
{notes}
</footer>
</main>
</body>
</html>"""
