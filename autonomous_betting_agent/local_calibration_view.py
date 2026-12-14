"""One calibration view for the Local Control Center and the standalone dashboard."""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping, Sequence

import pandas as pd
import streamlit as st

from .forecast_report import LEDGERS, REASONS, accuracy_sections, render_accuracy_html
from .forecast_settlement import can_settle, settle_forecast
from .local_access import local_access_required
from .local_calibration_review import review_calibration
from .storage import LocalStorage


def _authenticated_admin() -> bool:
    # Legacy local mode defaults to an open admin profile. Do not grant it writes.
    if local_access_required():
        session = st.session_state.get("aba_local_access_session")
        return isinstance(session, dict) and session.get("active") is True and session.get("role") == "admin"
    from owner_auth import SESSION_COOKIE, owner_session_active
    return owner_session_active(st.context.cookies.get(SESSION_COOKIE, ""))


def _render_settlement(rows: Sequence[Mapping[str, Any]], report: dict, store: LocalStorage, t) -> None:
    if st.session_state.pop("aba_forecast_saved", False):
        st.success(t("Final result saved. The review is up to date.",
                     "Se guardó el resultado final y se actualizó la revisión."))

    unresolved = {d["proof_id"] for d in report["decisions"] if d["reason"] == "unresolved"}
    if not unresolved:
        return
    pending = {r["proof_id"]: r for r in rows
               if isinstance(r.get("proof_id"), str) and r["proof_id"] in unresolved and can_settle(r)}
    if not pending:
        return
    if not store.using_sqlite:
        st.info(t("Recording a final result requires local SQLite storage.",
                  "Para registrar el resultado final se necesita almacenamiento local SQLite."))
        return
    if not _authenticated_admin():
        st.info(t("Sign in as an administrator to record a final result.",
                  "Inicia sesión como administrador para registrar el resultado final."))
        return

    with st.expander(t("Record a final result", "Registrar un resultado final")):
        st.caption(t(
            "Only eligible pending records appear here. Check the final result at the original source. "
            "ABA stores your entry and evidence link locally. This is a manual record without independent verification.",
            "Solo aparecen registros pendientes que cumplen los requisitos. Revisa el resultado final en la fuente original. "
            "ABA guarda tu captura y el enlace de evidencia localmente. Es un registro manual sin verificación independiente.",
        ))
        selected = st.selectbox(
            t("Pending forecast", "Pronóstico pendiente"), list(pending), index=None,
            format_func=lambda key: f"{pending[key]['event']} · {pending[key]['prediction']} · {key}",
            placeholder=t("Choose a forecast", "Elige un pronóstico"),
            key=f"aba_pending_forecast_{report['ledger']}",
        )
        if selected not in pending:
            return
        row = pending[selected]
        st.text(f"{row['sport']} · {row['event']}\n"
                f"{row['market_type']} · {row['prediction']} · {float(row['model_probability']):.2%}\n"
                f"{t('Start', 'Inicio')} · {row['event_start_utc']}\n"
                f"{t('Proof ID', 'ID de prueba')} · {selected}")
        # Never transfer a confirmation, outcome or evidence link to a different lock.
        key = f"aba_settlement_{selected}"
        grades = {"win": t("Win", "Victoria"), "loss": t("Loss", "Derrota"),
                  "push": t("Push", "Empate con reembolso"), "void": t("Void", "Anulado")}
        with st.form(key, enter_to_submit=False):
            grade = st.selectbox(t("Final result", "Resultado final"), list(grades), index=None,
                                 format_func=grades.get, key=f"{key}_grade",
                                 placeholder=t("Choose the result", "Elige el resultado"))
            source = st.text_input(t("Source name", "Nombre de la fuente"), max_chars=120, key=f"{key}_source")
            url = st.text_input(t("Public result URL", "Enlace público del resultado"), key=f"{key}_url",
                                help=t("Use an HTTPS URL without credentials, tokens, query parameters or fragments.",
                                       "Usa un enlace HTTPS sin credenciales, tokens, parámetros de consulta ni fragmentos."))
            confirmed = st.checkbox(t(
                "I checked this selection against the final result. Saving is permanent.",
                "Verifiqué esta selección con el resultado final. El registro es permanente.",
            ), key=f"{key}_confirmed")
            submitted = st.form_submit_button(t("Save final result", "Guardar resultado final"))
        if not submitted:
            return
        if grade not in grades or not confirmed:
            st.warning(t("Select a result and confirm that you checked it.",
                         "Selecciona un resultado y confirma que lo verificaste."))
            return
        try:
            saved = _authenticated_admin() and settle_forecast(
                store, selected, grade, source_name=source, source_url=url, confirmed=confirmed,
            )
        except ValueError:
            st.warning(t("Enter a source name and a public HTTPS link without private details, parameters or fragments.",
                         "Ingresa el nombre de la fuente y un enlace HTTPS público sin datos privados, parámetros ni fragmentos."))
            return
        except sqlite3.Error:
            st.error(t("Storage error. Refresh and check the record before trying again.",
                       "Error de almacenamiento. Actualiza y revisa el registro antes de volver a intentarlo."))
            return
        if not saved:
            st.warning(t("No changes saved. Refresh the review and check the pending record.",
                         "No se guardaron cambios. Actualiza la revisión y comprueba el registro pendiente."))
            return
        st.session_state["aba_forecast_saved"] = True
        st.rerun()


def render_calibration(rows: Sequence[Mapping[str, Any]], language: str, *, store: LocalStorage | None = None) -> None:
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
            "No local records yet. Import a private Odds Lock CSV in Local Control Center → Storage/Admin. "
            "An administrator can record final results for eligible pending forecasts here.",
            "Aún no hay registros locales. Importa un CSV privado de Odds Lock en Centro de Control Local → Almacenamiento/Admin. "
            "Un administrador puede registrar aquí los resultados finales de pronósticos pendientes que cumplan los requisitos.",
        ))
        return

    ledger = st.selectbox(t("Ledger to review", "Historial a revisar"), list(LEDGERS),
                          format_func=lambda key: t(*LEDGERS[key]), key="aba_calibration_ledger")
    report = review_calibration(rows, ledger=ledger)
    if store is not None:
        _render_settlement(rows, report, store, t)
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
        if report["manual_grades"]:
            st.caption(t("Scored forecasts with manually entered results, without independent verification",
                         "Pronósticos evaluados con resultados capturados manualmente, sin verificación independiente")
                       + f" · {report['manual_grades']}")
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
