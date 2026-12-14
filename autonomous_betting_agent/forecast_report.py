"""Bilingual aggregate report for the local accuracy dashboard. No row exports."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape

from .forecast_evaluation import MIN_BAND_EVENTS, MIN_SCOPE_EVENTS, PRIOR_WEIGHT
from .report_product_layer import sport_text


REASONS = {
    "included": ("Scored", "Evaluado"),
    "ledger": ("Research, demo, audit issue or unsupported ledger", "Investigación, demo, auditoría pendiente o historial incompatible"),
    "copy": ("Import copy", "Copia de importación"),
    "blocked": ("Watch only or blocked lock", "Solo observación o bloqueo inválido"),
    "identity": ("Incomplete event, market, selection or source", "Falta el evento, mercado, selección o fuente"),
    "digest": ("Missing or inconsistent lock ID or hash", "Falta el ID o el hash del registro, o no coincide"),
    "chronology": ("Invalid lock time or event has yet to start", "Hora de registro inválida o evento aún sin iniciar"),
    "values": ("Invalid probability, price or price source", "Probabilidad, cuota o fuente inválida"),
    "repeat": ("Repeated selection for the same event and market", "Selección repetida para el mismo evento y mercado"),
    "conflict": ("Conflicting results", "Resultados contradictorios"),
    "unresolved": ("No explicit win or loss", "Sin victoria o derrota explícita"),
    "grade_time": ("Invalid result time", "Hora del resultado inválida"),
}

LEDGERS = {
    "all": ("All local records", "Todos los registros locales"),
    "official": ("Official", "Oficial"),
    "client": ("Client", "Cliente"),
    "all_high_confidence": ("High confidence", "Alta confianza"),
    "research": ("Research", "Investigación"),
    "quarantine": ("Quarantine", "Cuarentena"),
    "learning_only": ("Learning only", "Solo aprendizaje"),
}


_MARKETS = {
    "moneyline": ("Moneyline", "Ganador"), "total": ("Total", "Total"),
    "spread": ("Spread", "Hándicap"), "team_total": ("Team total", "Total por equipo"),
    "run_line": ("Run line", "Hándicap de carreras"), "player_prop": ("Player prop", "Estadística de jugador"),
}


@dataclass(frozen=True)
class Section:
    title: str
    note: str
    headers: tuple[str, ...]
    rows: list[tuple]


def accuracy_sections(report: dict, language: str) -> list[Section]:
    """Use the same units, denominators and translations on screen and in print."""
    def t(en, es):
        return es if language == "es" else en

    if not report["scored"]:
        return []
    observed = t("Observed", "Observado")
    expected = t("Expected", "Esperado")
    rows = t("Rows", "Filas")
    events = t("Events", "Eventos")
    model = t("Model Brier", "Brier del modelo")
    price = t("Price Brier", "Brier de la cuota")
    compare = Section(
        t("Forecast error", "Error del pronóstico"),
        t("Lower Brier scores mean smaller squared errors. The price benchmark is 1 divided by decimal odds and includes the bookmaker margin. Equal event weighting averages errors within each event first.",
          "Un Brier menor indica menor error cuadrático. La referencia es 1 dividido entre la cuota decimal e incluye el margen de la casa. Para dar el mismo peso a cada evento, primero se promedian los errores de sus selecciones."),
        (t("Equal weight per", "Mismo peso por"), t("Count", "Cantidad"), model, price),
        [(t("Forecast", "Pronóstico"), report["scored"], f"{report['brier']:.4f}", f"{report['price_brier']:.4f}"),
         (t("Event", "Evento"), report["events"], f"{report['event_brier']:.4f}", f"{report['event_price_brier']:.4f}")],
    )
    bands = Section(
        t("Forecasts and results", "Pronósticos y resultados"),
        t(f"Mean forecast {report['expected']:.1%} · Observed win rate {report['observed']:.1%} · Average absolute gap between forecasts and results, weighted by band size, {report['ece'] * 100:.1f} percentage points. Each band includes its lower bound.",
          f"Pronóstico promedio {report['expected']:.1%} · Aciertos {report['observed']:.1%} · Diferencia absoluta media entre pronósticos y resultados, ponderada por el tamaño de cada rango, {report['ece'] * 100:.1f} puntos porcentuales. Cada rango incluye su límite inferior."),
        (t("Probability range", "Rango de probabilidad"), rows, expected, observed, t("Gap (pp)", "Diferencia (pp)")),
        [(b["bucket"], b["sample_size"], f"{b['expected_win_rate']:.1%}", f"{b['actual_win_rate']:.1%}",
          f"{b['gap'] * 100:+.1f}") for b in report["buckets"]],
    )
    segments = []
    for s in report["segments"]:
        sport = sport_text(s["sport"], language).replace("_", " ").title()
        market = s["market"].replace("_", " ").title()
        label = t(*_MARKETS.get(s["market"], (market, market)))
        segments.append((f"{sport} · {label}", s["rows"], s["events"], f"{s['expected']:.1%}",
                         f"{s['observed']:.1%}", f"{s['model']:.4f}", f"{s['price']:.4f}"))
    groups = Section(
        t("By sport and market", "Por deporte y mercado"),
        t("Each row has equal weight. Related selections and small samples can distort comparisons.",
          "Cada fila tiene el mismo peso. Las selecciones relacionadas y las muestras pequeñas pueden distorsionar la comparación."),
        (t("Sport and market", "Deporte y mercado"), rows, events, expected, observed, model, price), segments,
    )
    r = report["replay"]
    info = t(
        f"{r['rows']} of {r['dated']} dated forecasts qualified. Each lock needs results recorded strictly earlier from {MIN_SCOPE_EVENTS} events in the same sport and market, including {MIN_BAND_EVENTS} in its probability band. The simulation blends the band’s event win rates with {PRIOR_WEIGHT} observations at the original probability. Scores give each event equal weight. Live forecasts are unchanged.",
        f"Se incluyeron {r['rows']} de {r['dated']} pronósticos con hora de resultado. Cada registro requiere resultados previos de {MIN_SCOPE_EVENTS} eventos del mismo deporte y mercado, incluidos {MIN_BAND_EVENTS} de su rango de probabilidad. La simulación combina las tasas de acierto por evento del rango con {PRIOR_WEIGHT} observaciones a la probabilidad original. Cada evento tiene el mismo peso. Los pronósticos en vivo se mantienen sin cambios.",
    )
    if not r["rows"]:
        info += t(" More dated history is needed for a comparison.", " Se necesitan más resultados con fecha y hora para comparar.")
    replay = Section(
        t("Historical replay", "Simulación histórica"), info,
        (events, model, t("Simulated Brier", "Brier simulado"), price),
        [(r["events"], f"{r['model']:.4f}", f"{r['candidate']:.4f}", f"{r['price']:.4f}")] if r["rows"] else [],
    )
    return [compare, bands, groups, replay]


_STYLE = """
*{box-sizing:border-box}body{margin:0;background:#eff4f6;color:#17344a;font:16px/1.5 system-ui,sans-serif}
main{max-width:970px;margin:auto;background:white;padding:clamp(16px,4vw,42px)}
header{border-top:6px solid #138471;padding-top:14px}
strong{font-size:.82rem;letter-spacing:.1em;color:#096459}
h1,h2{line-height:1.15;letter-spacing:-.025em;margin:.45em 0}
h1{font-size:clamp(1.85rem,5vw,2.7rem)}h2{font-size:1.32rem;margin-top:1.35em}
p,footer{color:#415c6e;margin:8px 0 14px;font-size:.94rem}
aside{background:#e5f5f1;color:#094e46;padding:12px 16px;font-weight:650;border-radius:6px}
table{border-collapse:collapse;width:100%;font-size:.9rem;font-variant-numeric:tabular-nums}
th,td{padding:9px 10px;text-align:right;border-bottom:1px solid #d7e2e6;overflow-wrap:anywhere}
th{background:#edf4f5}th:first-child,td:first-child{text-align:left}
footer{border-top:2px solid #138471;padding-top:14px;margin-top:24px}
@media screen and (max-width:700px){
thead{position:absolute;clip-path:inset(100%);height:1px;width:1px;overflow:hidden}
table,tbody,tr{display:block}tr{margin:0 0 12px;border:1px solid #d7e2e6}
td,td:first-child{display:flex;justify-content:space-between;text-align:right;gap:10px;padding:6px 10px}
td:first-child{background:#edf4f5;font-weight:650}td:before{content:attr(data-label);text-align:left;color:#415c6e}
}
@page{margin:13mm}
@media print{body{background:white;font:10pt/1.3 system-ui,sans-serif}main{padding:0}h2,p{break-after:avoid}tr,aside,footer{break-inside:avoid}
th,td{font-size:9pt;padding:4px}p,footer{font-size:9pt;margin:5px 0 7px}
h1{font-size:20pt;margin:4px 0}h2{font-size:13pt;margin:12px 0 4px}header,footer{padding-top:6px}aside{padding:7px 10px}}
"""


def _section_html(section: Section) -> str:
    title = f"<h2>{escape(section.title)}</h2><p>{escape(section.note)}</p>"
    if not section.rows:
        return title
    head = "".join(f'<th scope="col">{escape(label)}</th>' for label in section.headers)
    rows = []
    for row in section.rows:
        cells = "".join(f'<td data-label="{escape(label)}">{escape(str(value))}</td>'
                        for label, value in zip(section.headers, row, strict=True))
        rows.append(f"<tr>{cells}</tr>")
    return title + f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def render_accuracy_html(report: dict, language: str) -> str:
    def t(en, es):
        return es if language == "es" else en

    title = t("Forecast accuracy", "Precisión de pronósticos")
    ledger = t(*LEDGERS[report["ledger"]])
    totals = t(f"{report['scored']} of {report['rows']} rows scored · {report['events']} events · {report['rows'] - report['scored']} excluded",
               f"{report['scored']} de {report['rows']} filas evaluadas · {report['events']} eventos · {report['rows'] - report['scored']} excluidas")
    manual = report.get("manual_grades", 0)
    if manual:
        totals += t(f" · Manually graded forecasts included: {manual}",
                    f" · Pronósticos con resultado manual incluidos: {manual}")
    sections = accuracy_sections(report, language)
    if report["exclusions"]:
        sections.append(Section(
            t("Excluded records", "Registros excluidos"),
            t("Only the first reason is counted per record.", "Solo se cuenta el primer motivo por registro."),
            (t("Reason", "Motivo"), t("Rows", "Filas")),
            [(t(*REASONS[key]), value) for key, value in sorted(report["exclusions"].items())],
        ))
    missing = report["missing_grade_times"]
    limits = t(
        f"Events are grouped by sport, name and start time. {missing} scored rows lack a result time and are excluded from the replay. Local checks match lock IDs and hashes. They cannot authenticate the source, timestamps or results. Historical scores do not predict future performance.",
        f"Los eventos se agrupan por deporte, nombre y hora de inicio. Se excluyeron de la simulación {missing} filas evaluadas sin hora de resultado. La revisión local comprueba los identificadores y hashes de los registros. No puede autenticar la fuente, las fechas ni los resultados. Las puntuaciones históricas no predicen el rendimiento futuro.",
    )
    return f"""<!doctype html><html lang="{t('en', 'es-MX')}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>ABA Signal Pro · {title}</title><style>{_STYLE}</style></head><body><main>
<header><strong>ABA SIGNAL PRO</strong><h1>{title}</h1><p>{ledger} · {escape(report['as_of'])}</p></header>
<aside>{totals}</aside>{''.join(_section_html(s) for s in sections)}
<footer>{limits}</footer></main></body></html>"""
