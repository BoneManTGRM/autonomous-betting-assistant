from __future__ import annotations

import hashlib

import pandas as pd
import streamlit as st

from autonomous_betting_agent.commercial_platform_tools import load_persistent_ledger, normalize_workspace_id
from autonomous_betting_agent.security import MAX_UPLOAD_BYTES
from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.local_access import require_streamlit_access
from autonomous_betting_agent.subscriber_exposure import LEDGERS, active_ledger
from autonomous_betting_agent.subscriber_entry import render_entry
from autonomous_betting_agent.subscriber_ledger import (
    BLOCKED, REVIEW, build_subscriber_ledger_reports_from_text, matches_workspace,
    results_worksheet, select_subscriber_ledger, subscriber_id,
    export_ledger_checks_csv,
    export_ledger_manifest_json,
    export_ledger_rows_csv,
    export_market_type_performance_csv,
    export_mistake_patterns_csv,
    export_sport_performance_csv,
    export_sportsbook_performance_csv,
    export_subscriber_ledger_json,
    export_subscriber_summaries_csv,
)

st.set_page_config(page_title="Subscriber Ledger", layout="wide")
LANG = render_app_sidebar("subscriber_ledger", language_key="subscriber_ledger_language")
require_streamlit_access(st, allow_roles={"admin"})
REPORT_KEY = "subscriber_ledger_report"
PAGE_CONTRACT_FIELDS = ("schema_version", "workspace_id", "ledger_run_id", "ledger_hash", "mode", "ledger_status", "ledger_row_count", "subscriber_count", "unique_event_count", "global_summary", "subscriber_summaries", "ledger_rows", "sport_performance", "market_type_performance", "sportsbook_performance", "mistake_patterns", "ledger_checks", "safety_gates", "preview_only", "files_written", "live_changes")

TEXT = {
    "en": {
        "title": "Subscriber Ledger", "caption": "Review settled results for all subscribers or one person.",
        "help": "Use a saved ledger with subscriber IDs, or import one CSV. Use the same stake units throughout. Each subscriber needs a unique ledger ID for each entry.",
        "workspace_id": "Workspace ID", "source": "Saved rows with subscriber IDs", "run": "Build ledger reports",
        "advanced": "Import CSV", "ledger_csv": "Paste ledger CSV", "upload": "Upload ledger CSV",
        "template": "Download blank CSV template", "invalid": "Choose one source. Upload a nonempty UTF-8 CSV up to 10 MB or paste the CSV below.",
        "manual": "Import the full history. Building a valid report sets the activity used for limits in this session.",
        "date": "Use the event ID from the market. Enter the event date as YYYY-MM-DD in Mexico City or a timestamp with an offset. Mark open entries pending and enter the recorded stake.",
        "active": "Entries used for limits in this workspace",
        "save": "Save a private backup in Subscriber Intelligence before closing this session.",
        "return": "Open Subscriber Intelligence",
        "replace": "Replace the history used for limits with these rows",
        "old": "Your previous history remains active. To change it, review the rows and confirm replacement.",
        "updated": "History updated. Rebuild the subscriber preview to apply current limits.",
        "entry": "Record a receipt or settle a pending entry",
        "scope": "View and download", "all": "All subscribers", "summary": "Summary", "global": "All results",
        "subs": "Subscribers", "rows": "Ledger rows", "sports": "Sports", "markets": "Markets",
        "books": "Sportsbooks", "patterns": "Mistake patterns", "checks": "Checks", "safety": "Technical details",
        "events": "Unique events", "net": "Profit / loss", "win_rate": "Win rate",
        "basis": "Win rate counts wins and losses. ROI uses all settled stakes, including pushes and cancellations. Missing receipts leave totals blank. Estimates exclude unspecified fees.",
        "blocked": "Resolve the input errors below before exporting. Check workspace, subscriber IDs, duplicate entries and settlement fields.",
        "review": "Some rows need review. See Checks for details.",
        "downloads": "Downloads for this selection",
        "privacy": "All subscribers are included. Keep these files private or select one subscriber above.",
        "download_json": "Ledger JSON", "download_rows": "Rows CSV", "download_subs": "Summaries CSV",
        "download_sports": "Sports CSV", "download_markets": "Markets CSV", "download_books": "Sportsbooks CSV",
        "download_patterns": "Patterns CSV", "download_checks": "Checks CSV", "download_manifest": "Manifest JSON",
        "preview_only": "Preview only", "no_files": "No files written.", "no_live": "No live changes.",
        "no_report": "Build the report to review results and download a copy.",
        "no_source": "No saved entries match this workspace and a subscriber ID. Import a CSV to begin.",
        "worksheet": "Results worksheet for", "prepare": "Download results worksheet",
        "worksheet_help": "The worksheet lists selections from this session. Enter only recorded prices, amounts, books and outcomes. Remove unused rows before importing.",
        "workspace_format": "Use a lowercase workspace ID of up to 48 letters, digits, hyphens or underscores.",
        "next": "Open Subscriber Export Center",
        "unavailable": "Saved ledger unavailable. You can still import a CSV.",
    },
    "es": {
        "title": "Historial de suscriptores", "caption": "Revisa los resultados de todos los suscriptores o de una sola persona.",
        "help": "Usa un historial guardado con ID de suscriptor o importa un CSV. Usa la misma unidad para todos los importes. Cada registro de un suscriptor debe tener un ID único.",
        "workspace_id": "ID del espacio de trabajo", "source": "Filas guardadas con ID de suscriptor", "run": "Generar informes",
        "advanced": "Importar CSV", "ledger_csv": "Pega el historial en formato CSV", "upload": "Subir archivo CSV",
        "template": "Descargar plantilla CSV en blanco", "invalid": "Elige una sola fuente. Sube un CSV UTF-8 con datos de hasta 10 MB o pega el texto.",
        "manual": "Importa el historial completo. Al generar un informe válido, los límites de la sesión usarán estos registros.",
        "date": "Usa el ID del evento del mercado. Anota la fecha del evento como AAAA-MM-DD en horario de la Ciudad de México o incluye el huso horario. Usa pending para registros abiertos e indica el monto real.",
        "active": "Registros que cuentan para los límites de este espacio",
        "save": "Guarda un respaldo privado en Análisis por suscriptor antes de cerrar la sesión.",
        "return": "Abrir análisis por suscriptor",
        "replace": "Sustituir el historial que se usa para los límites por estos registros",
        "old": "El historial anterior sigue activo. Para cambiarlo, revisa los registros y confirma la sustitución.",
        "updated": "Historial actualizado. Vuelve a generar la vista previa para aplicar los límites actuales.",
        "entry": "Registrar un comprobante o liquidar un registro pendiente",
        "scope": "Ver y descargar", "all": "Todos los suscriptores", "summary": "Resumen", "global": "Resultados generales",
        "subs": "Suscriptores", "rows": "Registros", "sports": "Deportes", "markets": "Mercados",
        "books": "Casas de apuestas", "patterns": "Patrones de errores", "checks": "Revisión", "safety": "Detalles técnicos",
        "events": "Eventos únicos", "net": "Ganancia / pérdida", "win_rate": "Aciertos",
        "basis": "La tasa de aciertos solo incluye victorias y derrotas. El ROI incluye todos los importes liquidados, incluso empates y cancelaciones. Si faltan datos, los totales quedan en blanco. Las estimaciones excluyen comisiones sin especificar.",
        "blocked": "Corrige los errores antes de exportar. Verifica el espacio de trabajo, los ID de suscriptor, los registros duplicados y los datos de liquidación.",
        "review": "Algunas filas requieren atención. Consulta la pestaña Revisión.",
        "downloads": "Descargas de esta selección",
        "privacy": "Se incluyen todos los suscriptores. Mantén estos archivos privados o elige un solo suscriptor arriba.",
        "download_json": "Historial JSON", "download_rows": "Registros CSV", "download_subs": "Resúmenes CSV",
        "download_sports": "Deportes CSV", "download_markets": "Mercados CSV", "download_books": "Casas de apuestas CSV",
        "download_patterns": "Patrones CSV", "download_checks": "Revisión CSV", "download_manifest": "Manifiesto JSON",
        "preview_only": "Vista previa", "no_files": "No se escribieron archivos.", "no_live": "Sin cambios en vivo.",
        "no_report": "Genera el informe para ver los resultados y descargar una copia.",
        "no_source": "No hay registros guardados con este espacio e ID de suscriptor. Importa un CSV para comenzar.",
        "worksheet": "Plantilla de resultados para", "prepare": "Descargar plantilla de resultados",
        "worksheet_help": "La plantilla incluye selecciones de esta sesión. Registra solo cuotas, importes, casas de apuestas y resultados observados. Elimina las filas sin usar antes de importar.",
        "workspace_format": "Usa un ID de hasta 48 letras minúsculas, dígitos, guiones bajos o guiones.",
        "next": "Abrir el centro de exportación de informes",
        "unavailable": "No se pudo leer el historial guardado. Puedes importar un CSV.",
    },
}
TEMPLATE = ("workspace_id,subscriber_id,ledger_id,date,event_id,event,sport,market_type,"
            "selection,line,team,player,prop_name,sportsbook,odds_taken,stake,result,profit_loss,fees_units\n")


def t(key: str) -> str:
    return TEXT.get(LANG, TEXT["en"])[key]


def _auto_ledger_csv(workspace_id: str) -> tuple[str, int]:
    # The shared proof loader merges several sources, including unscoped session data.
    try:
        frame = load_persistent_ledger(workspace_id=workspace_id, active_only=False)
    except Exception:
        st.warning(t("unavailable"))
        return "", 0
    rows = [row for row in frame.to_dict("records")
            if matches_workspace(row, workspace_id, require_id=True) and subscriber_id(row)]
    return (pd.DataFrame(rows).to_csv(index=False), len(rows)) if rows else ("", 0)


def _clear_report() -> None:
    st.session_state.pop(REPORT_KEY, None)
    st.session_state.pop("subscriber_export_center_report", None)
    st.session_state.pop("subscriber_ledger_scope", None)


def _activate(report):
    # Replace only the selected workspace, leaving historical proof storage untouched.
    st.session_state.setdefault(LEDGERS, {})[workspace_id] = report
    st.session_state["aba_subscriber_workspace"] = workspace_id
    for key in ("subscriber_intelligence_report", "subscriber_source_fingerprint",
                "subscriber_export_center_report", "subscriber_ledger_scope"):
        st.session_state.pop(key, None)
    st.session_state[REPORT_KEY] = report
    st.session_state["subscriber_ledger_updated"] = True
    st.rerun()


def _display(amount: float | None, fmt: str) -> str:
    return format(amount, fmt) if amount is not None else "—"


st.title(t("title"))
st.caption(t("caption"))
default = st.session_state.get("aba_subscriber_workspace", st.session_state.get("aba_test_window_id", "test_01"))
workspace_id = st.text_input(t("workspace_id"), value=default, key="subscriber_ledger_workspace_id").strip()
if workspace_id != normalize_workspace_id(workspace_id):
    _clear_report()
    st.error(t("workspace_format"))
    st.stop()
if st.session_state.get("subscriber_ledger_active_workspace") != workspace_id:
    st.session_state["subscriber_ledger_active_workspace"] = workspace_id
    st.session_state.pop("subscriber_ledger_csv", None)
    _clear_report()

active = active_ledger(st.session_state, workspace_id)
preview = st.session_state.get("subscriber_intelligence_report") or {}
if st.session_state.pop("subscriber_ledger_updated", False):
    st.success(t("updated"))
if active:
    st.caption(f"{t('active')} · {active['ledger_row_count']}")
    st.caption(t("save"))
st.page_link("pages/subscriber_intelligence.py", label=t("return"))
with st.expander(t("entry"), expanded=bool(preview) or bool(active and active["global_summary"]["pending"])):
    update = render_entry(st, workspace_id, LANG, preview, active)
    if update is not None:
        _activate(update)

auto_csv, auto_rows = _auto_ledger_csv(workspace_id)
st.caption(f"{t('source')} · {auto_rows}")
with st.expander(t("advanced"), expanded=not auto_rows):
    st.caption(t("help"))
    st.download_button(t("template"), TEMPLATE, file_name="aba_subscriber_ledger.csv", mime="text/csv",
                       key="subscriber_ledger_template")
    st.caption(t("date"))
    if preview.get("workspace_id") == workspace_id and preview.get("exposure_ledger_hash") == (active or {}).get("ledger_hash"):
        profiles = st.session_state.get("aba_subscriber_profiles", {}).get(workspace_id, [])
        saved = {p["subscriber_id"]: p for p in profiles}
        recipients = [p["subscriber_id"] for p in preview.get("profiles", [])
                      if p["enabled"] and p == saved.get(p["subscriber_id"])]
        if recipients:
            person = st.selectbox(t("worksheet"), recipients, key=f"subscriber_worksheet_{workspace_id}")
            worksheet = results_worksheet(preview, workspace_id, person)
            if worksheet:
                st.caption(t("worksheet_help"))
                st.download_button(t("prepare"), worksheet, f"aba_results_{workspace_id}.csv",
                                   mime="text/csv", key=f"subscriber_ledger_worksheet_{person}")
    upload = st.file_uploader(t("upload"), type=["csv"], key=f"subscriber_ledger_upload_{workspace_id}")
    pasted = st.text_area(t("ledger_csv"), key="subscriber_ledger_csv", height=130).strip()

try:
    if upload is not None:
        if pasted or not 0 < upload.size <= MAX_UPLOAD_BYTES:
            raise ValueError
        pasted = upload.getvalue().decode("utf-8-sig").strip()
        if not pasted:
            raise ValueError
    if len(pasted.encode("utf-8")) > MAX_UPLOAD_BYTES:
        raise ValueError
except ValueError:
    _clear_report()
    st.error(t("invalid"))
    st.stop()

if pasted:
    st.caption(t("manual"))
elif not auto_rows and not active:
    st.info(t("no_source"))
source = pasted or auto_csv
signature = hashlib.sha256(source.encode("utf-8")).hexdigest()
if signature != st.session_state.get("subscriber_ledger_input_hash"):
    st.session_state["subscriber_ledger_input_hash"] = signature
    _clear_report()

if st.button(t("run"), key="subscriber_ledger_run", type="primary", disabled=not source):
    candidate = build_subscriber_ledger_reports_from_text(workspace_id, source)
    if candidate["ledger_status"] != BLOCKED and active is None:
        _activate(candidate)
    st.session_state[REPORT_KEY] = candidate
report = st.session_state.get(REPORT_KEY) or (active if not pasted else None)
if not report:
    st.caption(t("no_report"))
    st.stop()
if report["ledger_status"] == BLOCKED:
    st.error(t("blocked"))
    st.dataframe(pd.DataFrame(report["errors"]).astype(str), hide_index=True)
    invalid = [{"ledger_id": row["ledger_id"], "accounting_issues": row["accounting_issues"]}
               for row in report["ledger_rows"] if row["accounting_quarantined"]]
    if invalid:
        st.dataframe(pd.DataFrame(invalid), hide_index=True)
    st.stop()

if active and report["ledger_hash"] != active["ledger_hash"]:
    st.warning(t("old"))
    if st.button(t("replace"), key=f"subscriber_ledger_replace_{report['ledger_hash']}"):
        _activate(report)
options = [""] + [row["subscriber_id"] for row in report["subscriber_summaries"]]
selected = st.selectbox(t("scope"), options, format_func=lambda sid: sid or t("all"), key="subscriber_ledger_scope")
if selected:
    report = select_subscriber_ledger(report, selected)
if report["ledger_status"] == REVIEW:
    st.warning(t("review"))

totals = report["global_summary"]
counts = st.columns(3)
counts[0].metric(t("rows"), report["ledger_row_count"])
counts[1].metric(t("events"), report["unique_event_count"])
counts[2].metric(t("subs"), report["subscriber_count"])
outcomes = st.columns(3)
outcomes[0].metric(t("net"), _display(totals["profit_loss"], ",.2f"))
outcomes[1].metric("ROI", _display(totals["roi"], ".1%"))
outcomes[2].metric(t("win_rate"), _display(totals["win_rate_ex_push_cancel"], ".1%"))
st.caption(t("basis"))

tables = {"summary": "subscriber_summaries", "rows": "ledger_rows", "sports": "sport_performance",
          "markets": "market_type_performance", "books": "sportsbook_performance", "patterns": "mistake_patterns",
          "checks": "ledger_checks"}
for tab, field in zip(st.tabs([t(key) for key in tables]), tables.values()):
    frame = pd.DataFrame(report[field])
    tab.dataframe(frame.astype(str) if field == "ledger_checks" else frame, hide_index=True)
with st.expander(t("safety")):
    st.json({field: report.get(field) for field in PAGE_CONTRACT_FIELDS if field not in tables.values()})

st.page_link("pages/subscriber_export_center.py", label=t("next"))
st.subheader(t("downloads"))
if not selected and report["subscriber_count"] > 1:
    st.warning(t("privacy"))
st.caption(" ".join(t(key) for key in ("preview_only", "no_files", "no_live")))
suffix = f"{workspace_id}_{report['ledger_hash'][-12:]}"
downloads = {
    "json": export_subscriber_ledger_json, "rows": export_ledger_rows_csv,
    "subs": export_subscriber_summaries_csv, "sports": export_sport_performance_csv,
    "markets": export_market_type_performance_csv, "books": export_sportsbook_performance_csv,
    "patterns": export_mistake_patterns_csv, "checks": export_ledger_checks_csv,
    "manifest": export_ledger_manifest_json,
}
columns = st.columns(3)
for index, (name, export) in enumerate(downloads.items()):
    ext, mime = ("json", "application/json") if name in ("json", "manifest") else ("csv", "text/csv")
    with columns[index % 3]:
        st.download_button(t(f"download_{name}"), export(report).encode("utf-8"),
                           file_name=f"aba_subscriber_ledger_{name}_{suffix}.{ext}", mime=mime,
                           key=f"subscriber_ledger_{name}_{report['ledger_hash']}")
