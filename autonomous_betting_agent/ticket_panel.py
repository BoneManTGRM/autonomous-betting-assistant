"""Shared Streamlit controls for Pro Predictor and Ticket Lab."""
import hashlib
import math
import io
import json
import os
import subprocess

import pandas as pd
import streamlit as st

from autonomous_betting_agent.ticket_research import (
    LAB, current_candidates, private_replay, read_summary, rollover, scenario, verify_study,
)

@st.fragment
def render_ticket_panel(lang, embedded=False):
    def tr(en, es):
        return es if lang == "es" else en


    def pct(x):
        return "—" if x is None else f"{x:.2%}"


    if not embedded:
        st.title(tr("Ticket Lab", "Laboratorio de boletos"))
    st.caption(tr("ABA 7.65 · MLB · Research only", "ABA 7.65 · MLB · Solo investigación"))
    st.info(tr("HOLD · No wagers, live odds imports or official records. Manual prices are unverified.",
               "EN PAUSA · Sin apuestas, importaciones en vivo ni registros oficiales. Cuotas manuales sin verificar."))
    price_tab, chain_tab, history_tab, proof_tab = st.tabs([
        tr("Parlay", "Combinada"), tr("Chain", "Cadena"),
        tr("Replay", "Historial"), tr("Evidence", "Evidencia")])

    with price_tab:
        if embedded:
            from .predictor_tickets import render_board
            render_board(current_candidates(st.session_state, "pro_predictor_latest_rows"), tr, pct)
        with st.expander(tr("Review current ABA selections", "Revisar selecciones actuales de ABA")):
            from autonomous_betting_agent.parlay_engine import analyze_parlay
            sources = {"pro_predictor_latest_rows": tr("Pro Predictor", "Predictor Pro"),
                       "fresh_odds_slate_builder_rows": tr("Fresh Odds Slate Builder", "Generador de cuotas recientes")}
            source = st.selectbox(tr("Source", "Fuente"), list(sources), format_func=sources.get, key="tl_source")
            candidates = current_candidates(st.session_state, source)
            if candidates:
                def describe(i):
                    r = candidates[i]
                    return f"{i+1} · {r.get('event', '')} · {r.get('selection', r.get('prediction',''))} · {r.get('sportsbook') or r.get('bookmaker','')}"
                chosen = st.multiselect(tr("Choose 2–4 legs", "Elige de 2 a 4 selecciones"), range(len(candidates)),
                                        format_func=describe, max_selections=4, key="tl_legs_" + source + hashlib.sha256(repr(candidates).encode()).hexdigest())
                if len(chosen) >= 2:
                    try:
                        audit = analyze_parlay([candidates[i] for i in chosen])
                        st.write(tr("Exposure", "Exposición"), audit["correlation_rating"])
                        st.write(tr("Estimated confidence", "Confianza estimada"), pct(audit.get("confidence")))
                        for reason in audit.get("reasons", []):
                            st.caption(reason)
                        st.caption(tr("The manual scenario below is separate. No combined price is inferred.",
                                      "El escenario manual es independiente. No se deduce una cuota combinada."))
                    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
                        st.warning(tr("Incomplete selections.", "Selecciones incompletas."))
            else:
                st.caption(tr("No candidates in this workspace. Open the source tool first.",
                              "No hay candidatos en este espacio. Abre primero la herramienta de origen."))
        st.subheader(tr("Manual ticket example · unverified inputs", "Ejemplo manual · datos sin verificar"))
        st.caption(tr("20% cut to winning profit · 0.5% fee per stake · 5-minute delay",
                      "Reducción del 20% sobre la ganancia · Comisión del 0.5% por importe · Demora de 5 minutos"))
        probability = st.number_input(tr("Ticket win probability (%)", "Probabilidad de ganar (%)"),
                                      0.01, 100., 80., key="tl_prob")
        left, right = st.columns(2)
        initial = left.number_input(tr("Initial combined odds", "Cuota combinada inicial"),
                                    1.001, 10000., 1.5, .01, format="%.3f", key="tl_initial")
        delayed = right.number_input(tr("Delayed combined odds", "Cuota combinada posterior"),
                                     1.001, 10000., 1.48, .01, format="%.3f", key="tl_late")
        delay = st.number_input(tr("Elapsed seconds", "Segundos transcurridos"), 0, 86400, 300, key="tl_delay")
        result = scenario(probability / 100, initial, delayed, delay)
        left, right = st.columns(2)
        left.metric(tr("Modeled ROI", "ROI estimado"), pct(result["roi"]))
        right.metric(tr("Required delayed price", "Cuota posterior mínima"), f"{result['required']:.5f}")
        labels = [
            tr("At least 80% probability", "Probabilidad mínima del 80%"),
            tr("Exactly 300 seconds", "Exactamente 300 segundos"),
            tr("Initial price covers 0.02 slippage", "Cuota inicial cubre una caída de 0.02"),
            tr("Delayed ROI at least 10%", "ROI posterior mínimo del 10%"),
            tr("Price drop at most 0.02", "Caída máxima de 0.02")]
        failures = [label for label, ok in zip(labels, result["checks"].values()) if not ok]
        if failures:
            st.warning(tr("Unmet conditions", "Condiciones incumplidas") + " · " + " · ".join(failures))
        else:
            st.info(tr("Manual scenario only. Modeled thresholds met.", "Solo escenario manual. Cumple los umbrales estimados."))
        st.download_button(tr("Save scenario", "Guardar escenario"), json.dumps(
            dict(result, probability=probability / 100, initial=initial, delayed=delayed, seconds=delay)),
            "aba-research-scenario.json", "application/json")

    with chain_tab:
        st.subheader(tr("Reinvest settled proceeds", "Reinvierte el saldo liquidado"))
        st.caption(tr("Each step uses the delayed price after five minutes and the same stress and fee. A loss stops the chain.",
                      "Cada paso usa la cuota a los cinco minutos con la misma reducción y comisión. Una pérdida termina la cadena."))
        length = st.selectbox(tr("Steps", "Pasos"), [2, 3, 4], key="tl_n")
        prices = [st.number_input(tr("Step", "Paso") + f" {i+1}", 1.001, 10000.,
                                  1.25, .01, format="%.3f", key=f"tl_step_{i}") for i in range(length)]
        loss = st.selectbox(tr("First losing step", "Primera pérdida"), list(range(length+1)),
                            format_func=lambda i: str(i) if i else tr("All wins", "Todos ganan"),
                            key=f"tl_loss_{length}")
        rows = rollover(prices, loss)
        st.metric(tr("Chain ROI", "ROI de la cadena"), pct(rows[-1][-1]-1))
        st.dataframe(pd.DataFrame(rows, columns=[tr("Step","Paso"), tr("Odds","Cuota"),
                     tr("Stake","Importe"), tr("Balance","Saldo")]), hide_index=True)
        st.caption(tr("Starts with one unit. Fees can leave a negative balance. This is a scenario, not a combined quote.",
                      "Inicia con una unidad. Las comisiones pueden dejar saldo negativo. Es un escenario sin cuota combinada."))

    with history_tab:
        st.subheader(tr("Compare matched starts", "Compara horarios en común"))
        st.caption(tr("Historical individual price products only. Files selected here are sent to this Streamlit server for this session.",
                      "Solo productos de cuotas individuales históricas. El archivo se envía a este servidor de Streamlit para esta sesión."))
        upload = st.file_uploader(tr("Replay summary JSON", "Resumen JSON"), type=["json"], key="tl_file", max_upload_size=1)
        archive = os.getenv("ABA_PRIVATE_REPLAY_ARCHIVE")
        if archive and st.button(tr("Run operator replay", "Ejecutar simulación privada"), disabled=upload is not None):
            st.session_state.pop("tl_data", None)
            try:
                with st.spinner(tr("Simulating games…", "Simulando juegos…")):
                    st.session_state.tl_data = private_replay(archive)
            except (OSError, ValueError, subprocess.SubprocessError, KeyError):
                st.error(tr("Replay unavailable. Check the archive and local research dependencies.",
                            "Simulación no disponible. Revisa el archivo y las dependencias locales."))
        summary, outputs = st.session_state.get("tl_data", (None, {}))
        if upload is not None:
            summary, outputs = None, {}
            try:
                summary = read_summary(upload.getvalue())
            except (ValueError, KeyError, TypeError, IndexError, RecursionError):
                st.error(tr("Invalid ABA research summary.", "Resumen de investigación no válido."))
        if summary:
            st.dataframe(pd.DataFrame.from_dict(summary["models"], orient="index").rename(columns={
                "graded": tr("Graded", "Evaluados"), "wins": tr("Wins", "Aciertos"),
                "win_rate": tr("Win rate", "Tasa de aciertos"), "roi": "ROI"}))
            name = st.selectbox(tr("Challenger", "Modelo alternativo"), list(summary["paired"]), key="tl_model")
            pair = summary["paired"][name]
            for label, item in [("7.62",pair["reference"]), (name,pair["challenger"])]:
                st.write(f"{label} · {item['wins']}/{item['graded']} · {pct(item['win_rate'])} · ROI {pct(item['roi'])}")
            if pair["delta_interval"]:
                st.write(tr("ROI difference interval", "Intervalo de diferencia de ROI"),
                         " / ".join(map(pct,pair["delta_interval"])))
                st.write(tr("Worst difference after excluding one date", "Peor diferencia al excluir una fecha"),
                         pct(pair["worst_drop_one_date"]))
            else:
                st.caption(tr("Insufficient paired dates.", "Faltan fechas comparables."))
            st.download_button(tr("Save summary", "Guardar resumen"), json.dumps(summary),
                               "summary.json", "application/json")
            if outputs:
                table = st.selectbox(tr("Research table", "Tabla de investigación"), list(outputs))
                st.dataframe(pd.read_csv(io.BytesIO(outputs[table])), hide_index=True)
                if st.button(tr("Clear session results", "Borrar resultados de la sesión")):
                    del st.session_state["tl_data"]
                    st.rerun()
        else:
            st.caption(tr("Use summary.json from the private replay. The operator can also configure a private archive.",
                          "Usa summary.json de la simulación privada. El operador también puede configurar un archivo privado."))

    with proof_tab:
        from research.aba765.evidence import rollover as settled_chain
        history = st.file_uploader(tr("Check settled chain JSON", "Revisar cadena liquidada en JSON"),
                                   type=["json"], key="tl_chain_file", max_upload_size=1)
        if history:
            try:
                steps = json.loads(history.getvalue())
                if not isinstance(steps, list) or not 2 <= len(steps) <= 4:
                    raise ValueError
                value = settled_chain(steps)
                if not math.isfinite(value):
                    raise ValueError
            except (TypeError, ValueError, KeyError, AttributeError, OverflowError, RecursionError):
                st.error(tr("Invalid chain, timing or settlement.", "Cadena, horario o liquidación inválidos."))
            else:
                st.metric(tr("Unverified chain ROI", "ROI de cadena sin verificar"), pct(value))

    with proof_tab:
        st.subheader(tr("Signed forward study", "Estudio prospectivo firmado"))
        st.write(tr("Checks every scheduled slot, signed passes, model locks, matching book and mirror quotes, and settlement. External review is still required.",
                    "Verifica cada horario, abstenciones firmadas, modelos registrados, cuotas coincidentes de dos fuentes y liquidación. Requiere revisión externa."))
        folder = os.getenv("ABA_PRIVATE_STUDY_DIR")
        if folder:
            if st.button(tr("Check study", "Verificar estudio")):
                try:
                    st.dataframe(pd.DataFrame.from_dict(verify_study(folder), orient="index"))
                except (OSError, ValueError, subprocess.SubprocessError):
                    st.error(tr("Evidence incomplete or inconsistent.", "Evidencia incompleta o contradictoria."))
        else:
            st.caption(tr("No signed study configured. Verified ROI is unavailable.",
                          "No hay estudio firmado configurado. ROI verificado no disponible."))
        st.download_button(tr("Download offline lab (English)", "Descargar laboratorio sin conexión (inglés)"),
                           (LAB / "lab.html").read_bytes(), "aba-lab.html", "text/html")
