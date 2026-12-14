"""Offline presentation for one subscriber's current, client-safe selections."""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from typing import Any, Mapping, Sequence

from .market_quote import MAX_AGE, utc_time
from .subscriber_intelligence import BET


def current_picks(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """A package could have sat idle even after the source was rechecked."""
    now = datetime.now(timezone.utc)
    picks = []
    for row in rows:
        if row.get("personal_action") != BET:
            continue
        observed = utc_time(row.get("price_timestamp"))
        start = utc_time(row.get("event_start_utc"))
        expiry = utc_time(row.get("expires_at_utc"))
        if (observed and start and expiry and observed <= now < expiry <= start
                and expiry - observed <= MAX_AGE):
            picks.append(row)
    return sorted(picks, key=lambda row: row["ev"], reverse=True)


def selection_label(row: Mapping[str, Any], es: bool) -> str:
    market = row["market_type"]
    if es:
        market = {
            "moneyline": "Ganador", "spread": "Hándicap", "run_line": "Línea de carreras",
            "total": "Total", "team_total": "Total del equipo", "player_prop": "Jugador",
        }.get(market, market)
    else:
        market = market.replace("_", " ").capitalize()
    return " · ".join(str(v) for v in (
        market, row.get("team"), row.get("player"), row.get("prop_name"), row["selection"], row.get("line")
    ) if v not in (None, ""))


def risk_label(row: Mapping[str, Any], es: bool) -> str:
    risk = str(row.get("risk_label") or "—")
    if es:
        return {"low": "bajo", "medium": "medio", "high": "alto"}.get(risk.lower(), risk)
    return risk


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
.meta, dt, footer { font-size:.875rem; color:#455e6b }
article { background:white; border:1px solid #c2d0d6; border-radius:1rem; margin-bottom:1rem;
          padding:clamp(1rem,4vw,1.6rem); break-inside:avoid }
.head { font-size:.85rem; color:#455e6b; margin-bottom:.6rem }
.selection { margin:.3rem 0 1rem; color:#006756; font-weight:650 }
dl { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:.95rem .75rem;
     border-top:1px solid #d5dfe3; padding:1rem 0 }
dd { font-weight:650; font-size:1.1rem }
.row { padding:.55rem 0; font-size:.875rem; border-top:1px solid #d5dfe3 }
.expiry { font-weight:700; color:#8b3c02; padding-bottom:0 }
footer { border-top:1px solid #c2d0d6; padding-top:1rem; break-inside:avoid }
footer p + p, article p + p { margin-top:.4rem }
@media (max-width:34rem) { dl { grid-template-columns:repeat(2,minmax(0,1fr)) } }
@media print {
  @page { margin:14mm }
  body { background:white; font-size:11pt }
  main { max-width:none; padding:0 }
  header { break-after:avoid }
  article { padding:12pt; border-radius:0 }
  dl { grid-template-columns:repeat(3,minmax(0,1fr)) }
}
"""


def _time(value: str) -> str:
    stamp = utc_time(value)
    if not stamp:
        raise ValueError("Invalid report time")
    return f'<time datetime="{stamp.isoformat()}">{stamp:%Y-%m-%d %H:%M:%S} UTC</time>'


def _card(row: Mapping[str, Any], index: int, es: bool) -> str:
    model = row.get("calibrated_probability") or row["model_probability"]
    fields = [
        ("Cuota decimal" if es else "Decimal odds", row["decimal_odds"]),
        ("Cuota mínima" if es else "Minimum odds", row["minimum_playable_odds"]),
        ("Monto sugerido" if es else "Suggested stake", row["recommended_stake"]),
        ("Prob. estimada" if es else "Model estimate", f"{model:.1%}"),
        ("Prob. implícita" if es else "Implied probability", f'{row["implied_probability"]:.1%}'),
        ("Valor esperado" if es else "Expected value", f'{row["ev"]:+.1%}'),
    ]
    metrics = "".join(f"<div><dt>{label}</dt><dd>{escape(str(value))}</dd></div>" for label, value in fields)
    return f"""<article>
<div class="head"><bdi>{index:02} / {escape(row['sportsbook'])}</bdi>
<span>{"Riesgo" if es else "Risk"} · {escape(risk_label(row, es).capitalize())}</span></div>
<h2><bdi>{escape(row['event'])}</bdi></h2>
<p class="selection"><bdi>{escape(selection_label(row, es))}</bdi></p>
<dl>{metrics}</dl>
<div class="row">{"Inicio" if es else "Event starts"} {_time(row['event_start_utc'])}</div>
<div class="row">{"Cuota observada" if es else "Price observed"} {_time(row['price_timestamp'])}</div>
<div class="row expiry">{"Vence" if es else "Expires"} {_time(row['expires_at_utc'])}</div>
</article>"""


def render_html(name: str, subscriber_id: str, generated: str, rows: Sequence[Mapping[str, Any]], es: bool) -> str:
    """Render only the selected recipient's public fields, without script or external assets."""
    picks = current_picks(rows)
    cards = "".join(_card(row, i, es) for i, row in enumerate(picks, 1))
    if not picks:
        cards = ("<article><h2>SIN APUESTA</h2><p>Ninguna selección cumple todos los criterios actuales.</p></article>"
                 if es else "<article><h2>NO BET</h2><p>No selection meets all current criteria.</p></article>")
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
{"Revisa la selección si cambia la cuota o al vencer el plazo." if es else "Recheck each selection when its price changes or expires."}</p>
<p>{"Análisis informativo. Los montos están en las unidades del perfil. No hay apuestas automáticas ni ganancias garantizadas."
     if es else "Research preview. Stakes use the units in your profile. No automatic wagering or guaranteed returns."}</p>
</footer>
</main>
</body>
</html>"""
