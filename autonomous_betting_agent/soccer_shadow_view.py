"""Session-only soccer research. A rerun discards results, including on input changes."""
from __future__ import annotations

import hashlib
import json

import streamlit as st

PREFIX = "aba_prospective_v1_soccer_v1_"
ERRORS = {
    "archive": ("Use two dated results files for one division, earlier first. The test file needs B365H, B365D and B365A.",
                "Usa dos archivos de resultados de una división, primero el más antiguo. La prueba requiere B365H, B365D y B365A."),
    "history": ("Use past-day final scores from one division. Both teams need history 7–365 days before kickoff.",
                "Usa resultados finales de días anteriores de una división. Ambos equipos deben tener partidos de 7 a 365 días antes del inicio."),
    "fixture": ("Check the division, team names and sportsbook.", "Revisa la división, los equipos y la casa de apuestas."),
    "prices": ("Enter three valid decimal odds greater than 1 from the same book.",
               "Ingresa tres momios decimales mayores que 1 de la misma casa."),
    "clock": ("Check the UTC dates. Use a recent observation and a future kickoff.",
              "Revisa las horas UTC. Usa una observación reciente y un inicio futuro."),
    "packet": ("Select the original pregame JSON files without edits.",
               "Selecciona los archivos JSON originales previos al partido, sin cambios."),
    "results": ("Check the updated Football-Data results CSV.", "Revisa el CSV actualizado de resultados de Football-Data."),
    "limit": ("Check file sizes and counts.", "Revisa el tamaño y la cantidad de archivos."),
}


def _download(data, name, tr):
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    st.download_button(tr("Download private JSON", "Descargar JSON privado"), payload,
                       file_name=f"aba_soccer_{name}_{digest}.json", mime="application/json",
                       key=PREFIX + "download_" + digest, on_click="ignore")


def _prepare(tr, outcomes):
    history = st.file_uploader(tr("Past Football-Data results · 1–5 CSVs from one division",
                                  "Resultados anteriores de Football-Data · 1–5 CSV de una sola división"),
                               type="csv", accept_multiple_files=True, max_upload_size=2, key=PREFIX + "history")
    st.caption(tr("Use at least 50 completed games from past days, 7–365 days before kickoff. Copy Div, HomeTeam and AwayTeam exactly. Enter UTC times in ISO 8601 (Z or +00:00), kickoff to the exact minute and prices no older than five minutes.",
                  "Usa al menos 50 partidos finalizados de días anteriores, de 7 a 365 días antes del inicio. Copia Div, HomeTeam y AwayTeam sin cambios. Usa UTC en formato ISO 8601 (Z o +00:00), inicio al minuto exacto y momios de hace cinco minutos como máximo."))
    fields = {}
    for column, (key, label) in zip(st.columns(3), [
        ("league", tr("Division code", "Código de división")),
        ("home", tr("Home team", "Equipo local")),
        ("away", tr("Away team", "Equipo visitante")),
    ]):
        fields[key] = column.text_input(label, key=PREFIX + key).strip()
    a, b = st.columns(2)
    fields["kickoff"] = a.text_input(tr("Kickoff · UTC", "Inicio · UTC"), key=PREFIX + "kickoff").strip()
    fields["observed_at"] = b.text_input(tr("Price observation · UTC", "Observación del momio · UTC"),
                                         key=PREFIX + "observed_at").strip()
    fields["bookmaker"] = st.text_input(tr("Sportsbook", "Casa de apuestas"), key=PREFIX + "bookmaker").strip()
    st.caption(tr("Decimal odds for the same full-time 1X2 market at one book.",
                  "Momios decimales del mismo mercado 1X2 al final del tiempo reglamentario en una sola casa."))
    prices = {side: col.number_input(label, value=None, step=.01, format="%.4f", key=PREFIX + side)
              for col, (side, label) in zip(st.columns(3), outcomes.items())}
    if not st.button(tr("Create pregame record", "Crear registro previo"), key=PREFIX + "create", type="primary"):
        return
    if not history or len(history) > 5:
        raise ValueError("history" if not history else "limit")
    if any(price is None for price in prices.values()):
        raise ValueError("prices")
    from .soccer_packets import create_packet
    packet = create_packet([file.getvalue() for file in history], prices=prices, **fields)
    st.caption(f"{tr('Historical games', 'Partidos anteriores')} · {packet['history_games']}  |  "
               f"{tr('Recorded', 'Registro')} · {packet['captured_at']}")
    st.dataframe([{tr("Outcome", "Resultado"): label, tr("Model", "Modelo"): f"{packet['model'][side]:.2%}",
                   tr("Market without margin", "Mercado sin margen"): f"{packet['market'][side]:.2%}"}
                  for side, label in outcomes.items()], hide_index=True)
    _download(packet, "pregame", tr)


def _targets(result, tr):
    if not result.get("target_audits"):
        return
    from .forecast_report import target_section, target_table_html

    with st.expander(tr("Win rate, coverage and paper returns", "Aciertos, cobertura y rendimiento simulado")):
        st.caption(tr("Each cutoff uses one top selection per match. Higher hit rates can still lose money. "
                      "The thresholds overlap. Read each column separately. Fewer than 100 decisions or 20 dates is too little evidence.",
                      "Cada umbral usa una selección principal por partido. Una tasa alta de aciertos puede generar pérdidas. "
                      "Los grupos se superponen. Lee cada columna por separado. Con menos de 100 decisiones o 20 fechas hay muy pocos datos."))
        for key, label in [
            ("model", tr("Scores-only model", "Modelo de marcadores")),
            ("market", tr("Market without margin", "Mercado sin margen")),
            ("agreement_value", tr("Agreement and positive estimated value", "Coincidencia y valor estimado positivo")),
        ]:
            st.markdown(f"**{label}**")
            if key == "agreement_value":
                st.caption(tr("Both forecasts must favor the same outcome and each must clear the cutoff. "
                              "Model probability times decimal price must exceed 1. This is an unverified estimate.",
                              "Ambos pronósticos deben favorecer el mismo resultado y alcanzar el umbral. "
                              "La probabilidad del modelo multiplicada por el momio decimal debe superar 1. "
                              "Es una estimación sin verificar."))
            audit = result["target_audits"][key]
            section = target_section({"target_audit": audit}, tr("en", "es"))
            if section is None:
                st.caption(tr("No eligible selections.", "No hay selecciones elegibles."))
            else:
                st.html(target_table_html(section))
        st.caption(tr("Coverage uses all distinct submitted matches. A win earns the decimal price minus one "
                      "and a loss costs one unit. Pending outcomes are excluded from the win rate and return. "
                      "The 95% Wilson intervals describe past results. Dates are match days for archives and UTC "
                      "capture days for manual records. No model is promoted.",
                      "La cobertura incluye todos los partidos distintos recibidos. Un acierto gana el momio decimal "
                      "menos uno y una pérdida cuesta una unidad. Los pendientes no cuentan para la tasa de aciertos "
                      "ni el rendimiento. Los intervalos de Wilson del 95% describen resultados pasados. Las fechas "
                      "son las de los partidos en archivos históricos y las de registro en UTC para capturas manuales. "
                      "Ningún modelo pasa a producción."))


def _review(tr, outcomes):
    st.caption(tr("Use final scores only. Allow at least 90 minutes after kickoff. Results are unauthenticated.",
                  "Usa solo marcadores finales. Espera al menos 90 minutos después del inicio. Los resultados no están autenticados."))
    prior = st.file_uploader(tr("Original pregame records · up to 200 JSON files, 256 KB each",
                                "Registros originales previos al partido · hasta 200 archivos JSON de 256 KB cada uno"),
                             type="json", accept_multiple_files=True, key=PREFIX + "prior", max_upload_size=2)
    results = st.file_uploader(tr("Updated Football-Data results CSV", "CSV actualizado de resultados de Football-Data"),
                               type="csv", max_upload_size=2, key=PREFIX + "results")
    st.caption("Div, Date (DD/MM/YYYY), Time (HH:MM Europe/London), HomeTeam, AwayTeam, FTHG, FTAG, FTR")
    if not st.button(tr("Compare results", "Comparar resultados"), key=PREFIX + "compare", type="primary"):
        return
    if not prior or len(prior) > 200:
        raise ValueError("packet" if not prior else "limit")
    if results is None:
        raise ValueError("results")
    from .soccer_packets import review_packets
    report = review_packets([file.getvalue() for file in prior], results.getvalue())
    scored, unique = report["scored"], report["unique_events"]
    coverage = f"{scored / unique:.1%}" if unique else "—"
    st.metric(tr("Scored / unique fixtures", "Evaluados / partidos únicos"), f"{scored} / {unique} · {coverage}")
    st.caption(" · ".join(f"{label} {report[key]}" for key, label in [
        ("submitted", tr("Submitted", "Recibidos")), ("duplicates", tr("Duplicates", "Duplicados")),
        ("pending", tr("Pending", "Pendientes")), ("excluded", tr("Excluded", "Excluidos"))]))
    if scored:
        st.caption(tr("Averages on the same scored fixtures. Lower scores are better.",
                      "Promedios sobre los mismos partidos evaluados. Un valor menor indica menos error."))
        st.dataframe([{tr("Forecast", "Pronóstico"): label, "Brier": f"{report[key + '_brier']:.5f}",
                       tr("Log loss", "Pérdida logarítmica"): f"{report[key + '_log_loss']:.5f}"}
                      for key, label in [("model", tr("Model", "Modelo")),
                                         ("market", tr("Market without margin", "Mercado sin margen"))]], hide_index=True)
    else:
        st.info(tr("No paired results to score yet.", "Aún no hay resultados comparables para evaluar."))
    statuses = {"scored": tr("Scored", "Evaluado"), "pending": tr("Pending", "Pendiente"),
                "duplicate": tr("Duplicate", "Duplicado"), "conflict": tr("Conflict", "Conflicto"),
                "time_mismatch": tr("Kickoff mismatch", "Inicio distinto"),
                "too_early": tr("Too early to score", "Aún no se puede evaluar")}
    st.dataframe([{tr("Fixture", "Partido"): row["event"], tr("Status", "Estado"): statuses[row["status"]],
                   tr("Result", "Resultado"): outcomes.get(row["actual"], "—")} for row in report["rows"]], hide_index=True)
    _targets(report, tr)
    _download(report, "review", tr)


def _archive(tr):
    st.caption(tr("Historical research only. The scores-only model uses games 7–365 days earlier. The comparison uses Bet365 home, draw and away prices with the margin removed. Exact price times are unknown.",
                  "Solo investigación histórica. El modelo usa resultados de 7 a 365 días antes. La referencia usa momios de Bet365 para local, empate y visitante sin margen. Se desconoce la hora exacta de cada momio."))
    st.markdown(tr("Download two consecutive completed seasons of the same division from [Football-Data](https://www.football-data.co.uk/data.php). Use the original CSV files.",
                   "Descarga dos temporadas consecutivas completas de la misma división en [Football-Data](https://www.football-data.co.uk/data.php). Usa los archivos CSV originales."))
    earlier = st.file_uploader(tr("Earlier season · history", "Temporada anterior · historial"),
                               type="csv", max_upload_size=2, key=PREFIX + "earlier")
    later = st.file_uploader(tr("Later season · test", "Temporada posterior · prueba"),
                             type="csv", max_upload_size=2, key=PREFIX + "later")
    if not st.button(tr("Compare seasons", "Comparar temporadas"), key=PREFIX + "replay", type="primary"):
        return
    if earlier is None or later is None:
        raise ValueError("archive")
    from .soccer_packets import compare_archive
    try:
        result = compare_archive(earlier.getvalue(), later.getvalue())
    except ValueError:
        raise ValueError("archive") from None
    summary = result["summary"]
    n = summary["scored"]
    st.metric(tr("Scored / test rows", "Evaluados / filas de prueba"), f"{n} / {result['test_rows']}")
    st.caption(f"{result['league']} · {result['start']} – {result['end']}  |  "
               f"{tr('Match dates', 'Fechas de partidos')} {summary['day_count']}  |  "
               f"{tr('History rows excluded', 'Filas históricas excluidas')} {len(result['history_exclusions'])}")
    if n:
        def column(key):
            scores = summary[key]
            return [f"{scores['hits']} ({scores['accuracy']:.1%})", f"{scores['brier']:.5f}",
                    f"{scores['log_loss']:.5f}", f"{scores['ece10']:.2%}"]

        # Put metrics down the page so neither forecast disappears off a phone screen.
        st.table({tr("Metric", "Métrica"): [tr("Correct", "Aciertos"), "Brier",
                                             tr("Log loss", "Pérdida logarítmica"), "ECE"],
                  tr("Model", "Modelo"): column("model"), tr("Market", "Mercado"): column("market")},
                 hide_index=True)
        st.caption(tr("Lower Brier, log loss and calibration error (ECE) are better. Correct counts the most likely outcome. These scores do not measure betting returns.",
                      "Un valor menor de Brier, pérdida logarítmica y error de calibración (ECE) es mejor. Aciertos cuenta el resultado más probable. Estos datos no miden la rentabilidad."))
        if summary["interval_95"]:
            lo, hi = summary["interval_95"]["brier"]
            st.write(tr("Brier difference (model minus market), 95% interval by match date",
                        "Diferencia de Brier (modelo menos mercado), intervalo del 95% por fecha de partido"),
                     f"{lo:+.5f} … {hi:+.5f}")
        else:
            st.caption(tr("Intervals require at least 100 games and 20 match dates.",
                          "Los intervalos requieren al menos 100 partidos y 20 fechas."))
    else:
        st.info(tr("No matched games to score.", "No hay partidos comparables para evaluar."))
    if result["exclusions"]:
        st.warning(tr("Some test rows were excluded. The download lists every reason.",
                      "Se excluyeron algunas filas de prueba. La descarga incluye los motivos."))
    _targets(result, tr)
    _download(result, "archive", tr)


def render_soccer_comparison(language):
    es = language.lower().startswith("es")

    def tr(en, mx):
        return mx if es else en

    st.subheader(tr("Soccer comparison", "Comparación de fútbol"))
    st.caption(tr("Manual, unverified research. No live prices, training or betting advice. Save the JSON locally before making changes or leaving.",
                  "Investigación manual sin verificar. Sin momios en vivo, entrenamiento ni consejos de apuesta. Guarda el JSON en tu dispositivo antes de hacer cambios o salir."))
    modes = {"pregame": tr("Before kickoff", "Antes del partido"),
             "results": tr("Review results", "Revisar resultados"),
             "archive": tr("Historical comparison", "Comparación histórica")}
    mode = st.radio(tr("Stage", "Etapa"), list(modes), horizontal=True, key=PREFIX + "stage",
                    format_func=modes.get)
    outcomes = {"H": tr("Home win", "Gana local"), "D": tr("Draw", "Empate"), "A": tr("Away win", "Gana visitante")}
    try:
        if mode == "archive":
            _archive(tr)
        else:
            (_prepare if mode == "pregame" else _review)(tr, outcomes)
    except ValueError as exc:
        st.error(ERRORS.get(str(exc), ("Check the supplied files and inputs.", "Revisa los archivos y datos."))[es])
