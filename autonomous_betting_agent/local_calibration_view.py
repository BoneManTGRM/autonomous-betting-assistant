"""One calibration view for the Local Control Center and the standalone dashboard."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

import pandas as pd
import streamlit as st

from .local_calibration_review import review_calibration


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

    if report["scored"]:
        cols = st.columns(2)
        cols[0].metric(t("Model Brier score", "Brier del modelo"), f"{report['brier']:.4f}")
        cols[1].metric(t("Price Brier score", "Brier de las cuotas"), f"{report['price_brier']:.4f}")
        st.caption(t(
            "Lower scores mean smaller squared errors. Both scores use the same rows. The price comparison uses 1 ÷ decimal odds, including the bookmaker margin. "
            "Small samples and related selections can distort the comparison. It cannot establish future performance.",
            "Una puntuación menor indica menor error cuadrático. Ambos cálculos usan las mismas filas. La referencia usa 1 ÷ cuota decimal e incluye el margen de la casa. "
            "Las muestras pequeñas y las selecciones relacionadas pueden distorsionar la comparación. No predice el rendimiento futuro.",
        ))
        if report["missing_grade_times"]:
            st.caption(t("Scored rows without a recorded result time", "Filas evaluadas sin hora de resultado")
                       + f" · {report['missing_grade_times']}")

        st.markdown(t("**Forecasts and results**", "**Pronósticos y resultados**"))
        bucket = t("Probability range", "Rango de probabilidad")
        count = t("Rows", "Filas")
        observed = t("Observed", "Observado")
        expected = t("Expected", "Esperado")
        gap = t("Observed − expected", "Observado − esperado")
        frame = pd.DataFrame(report["buckets"]).rename(columns={
            "bucket": bucket, "sample_size": count, "expected_win_rate": expected,
            "actual_win_rate": observed, "gap": gap,
        })
        st.bar_chart(frame.set_index(bucket)[[expected, observed]] * 100, stack=False, sort=False,
                     y_label=t("Win rate (%)", "Aciertos (%)"))
        for col in (expected, observed, gap):
            frame[col] = frame[col].map("{:.1%}".format)
        st.dataframe(frame, hide_index=True)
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
                 t("Review", "Revisión"): t(*REASONS[row["reason"]])}
                for row in report["decisions"]
            ]), hide_index=True)
