"""One calibration view for the Local Control Center and the standalone dashboard."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

import pandas as pd
import streamlit as st

from .local_calibration_review import review_calibration
from .forecast_report import LEDGERS, REASONS, accuracy_sections, render_accuracy_html


def render_calibration(rows: Sequence[Mapping[str, Any]], language: str) -> None:
    def t(en: str, es: str) -> str:
        return es if language == "es" else en

    st.subheader(t("Forecast calibration", "Calibración de pronósticos"))
    st.caption(t(
        "Review local Odds Lock Pro records with a matching ID and hash, a pre-event lock and a recorded win or loss. "
        "Local checks cannot authenticate the source, time or result.",
        "Revisa registros locales de Odds Lock Pro con ID y hash coincidentes, registro previo al evento y una victoria o derrota. "
        "La revisión local no puede autenticar la fuente, la hora ni el resultado.",
    ))
    if not rows:
        st.info(t(
            "No local records yet. Import a graded private Odds Lock CSV in Local Control Center → Storage/Admin.",
            "Aún no hay registros locales. Importa un CSV privado de Odds Lock con resultados en Centro de Control Local → Almacenamiento/Admin.",
        ))
        return

    ledger = st.selectbox(t("Ledger to review", "Historial a revisar"), list(LEDGERS),
                          format_func=lambda key: t(*LEDGERS[key]), key="aba_calibration_ledger")
    report = review_calibration(rows, ledger=ledger)
    cols = st.columns(3)
    cols[0].metric(t("Scored rows", "Filas evaluadas"), f"{report['scored']} / {report['rows']}")
    cols[1].metric(t("Events scored", "Eventos evaluados"), report["events"])
    cols[2].metric(t("Excluded rows", "Filas excluidas"), report["rows"] - report["scored"])

    if report["rows"]:
        st.download_button(
            t("Download accuracy report", "Descargar informe de precisión"),
            render_accuracy_html(report, language).encode("utf-8"),
            file_name=f"aba-accuracy-{ledger}-{language}.html", mime="text/html",
            key="aba_calibration_export", on_click="ignore",
        )
        st.caption(t("Print the HTML report or save it as a PDF in your browser. It omits individual records.",
                     "Imprime el informe HTML o guárdalo como PDF en tu navegador. Omite los registros individuales."))

    if report["scored"]:
        compare, bands, groups, replay = accuracy_sections(report, language)
        cols = st.columns(2)
        cols[0].metric(t("Model Brier score", "Brier del modelo"), f"{report['brier']:.4f}")
        cols[1].metric(t("Price Brier score", "Brier de las cuotas"), f"{report['price_brier']:.4f}")
        st.caption(compare.note)
        st.caption(t("Historical scores do not predict future performance.",
                     "Las puntuaciones históricas no predicen el rendimiento futuro."))
        st.dataframe(pd.DataFrame(compare.rows, columns=compare.headers), hide_index=True)
        if report["missing_grade_times"]:
            st.caption(t("Scored rows without a recorded result time", "Filas evaluadas sin hora de resultado")
                       + f" · {report['missing_grade_times']}")

        st.markdown(f"**{bands.title}**")
        st.caption(bands.note)
        bucket, count, expected, observed, _ = bands.headers
        frame = pd.DataFrame(report["buckets"]).rename(columns={
            "bucket": bucket, "expected_win_rate": expected, "actual_win_rate": observed,
        })
        st.bar_chart(frame.set_index(bucket)[[expected, observed]] * 100, stack=False, sort=False,
                     y_label=t("Win rate (%)", "Aciertos (%)"))
        st.dataframe(pd.DataFrame(bands.rows, columns=bands.headers), hide_index=True)
        for section in (groups, replay):
            st.markdown(f"**{section.title}**")
            st.caption(section.note)
            if section.rows:
                st.dataframe(pd.DataFrame(section.rows, columns=section.headers), hide_index=True)
        with st.expander(t("Results by decimal odds", "Resultados por cuota decimal")):
            odds = pd.DataFrame(report["odds_bands"])
            odds["win_rate"] = odds["win_rate"].map("{:.1%}".format)
            odds.columns = [t("Odds", "Cuotas"), count, t("Win rate", "Aciertos")]
            st.dataframe(odds, hide_index=True)
    else:
        st.info(t("No rows in this view qualify for scoring.", "Ninguna fila de esta vista cumple los requisitos de evaluación."))

    if report["exclusions"]:
        st.markdown(t("**Why rows were excluded**", "**Motivos de exclusión**"))
        st.dataframe(pd.DataFrame([
            {t("First reason", "Primer motivo"): t(*REASONS[key]), t("Rows", "Filas"): count}
            for key, count in report["exclusions"].items()
        ]), hide_index=True)
    if report["rows"]:
        with st.expander(t("Review individual records", "Revisar registros individuales")):
            st.caption(t(
                "Events are grouped by sport, name and start time. Repeated locks for the same market and prediction are excluded across ledgers before grading. "
                "Different selections for one event count separately.",
                "Los eventos se agrupan por deporte, nombre y hora de inicio. Se excluyen las repeticiones del mismo mercado y pronóstico entre historiales antes de evaluar. "
                "Las distintas selecciones de un evento cuentan por separado.",
            ))
            st.dataframe(pd.DataFrame([
                {t("Proof ID", "ID de prueba"): row["proof_id"], t("Event", "Evento"): row["event"],
                 t("Review", "Revisión"): t(*REASONS[row["reason"]]),
                 t("Result", "Resultado"): {"WIN": t("Win", "Victoria"), "LOSS": t("Loss", "Derrota")}.get(row.get("grade"), ""),
                 t("Model", "Modelo"): f"{row['forecast']:.2%}" if "forecast" in row else "",
                 t("Implied", "Implícita"): f"{row['implied']:.2%}" if "implied" in row else "",
                 t("Squared error", "Error cuadrático"): f"{row['error']:.4f}" if "error" in row else ""}
                for row in report["decisions"]
            ]), hide_index=True)
