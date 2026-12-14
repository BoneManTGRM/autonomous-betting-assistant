from __future__ import annotations

import json
from functools import partial

import streamlit as st

from autonomous_betting_agent.commercial_platform_tools import normalize_workspace_id
from autonomous_betting_agent.security import sanitize_filename
from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.local_access import require_streamlit_access
from autonomous_betting_agent.subscriber_export_center import (
    BLOCKED, READY,
    build_subscriber_export_center_from_text,
    csv_from_rows,
    export_admin_dashboard_json,
    export_client_safe_rows_csv,
    export_export_checks_csv,
    export_export_manifest_json,
    export_package_index_csv,
    export_partner_summary_csv,
    export_plan_distribution_csv,
    export_risk_distribution_csv,
    export_subscriber_export_center_json,
    export_subscriber_text,
    stable_hash,
    subscriber_package,
)

st.set_page_config(page_title="Subscriber Export Center", layout="wide")
LANG = render_app_sidebar("subscriber_export_center", language_key="subscriber_export_center_language")
require_streamlit_access(st, allow_roles={"admin"})
REPORT_KEY = "subscriber_export_center_report"
PAGE_CONTRACT_FIELDS = (
    "schema_version", "workspace_id", "export_run_id", "export_hash", "mode", "export_status",
    "package_count", "admin_dashboard_summary", "export_packages", "package_index_rows",
    "partner_summary_rows", "plan_distribution_rows", "risk_distribution_rows", "export_checks",
    "safety_gates", "preview_only", "files_written", "live_changes",
)

TEXT = {
    "en": {
        "title": "Subscriber Export Center",
        "caption": "Choose a recipient and review their report before downloading. Nothing is sent automatically.",
        "workspace_id": "Workspace ID", "run": "Build export package",
        "advanced": "Use saved reports or narrow the recipient list",
        "help": "Leave inputs blank to use this session. Paste complete JSON exports from the same workspace to replace them.",
        "intelligence_json": "Subscriber Intelligence JSON", "ledger_json": "Subscriber Ledger JSON",
        "profiles_csv": "Optional CSV of subscriber_id values, including the header",
        "summary": "Export summary", "admin": "Admin only · All recipients",
        "packages": "Recipient", "index": "Package index", "partners": "Partner summary",
        "plans": "Plans", "risks": "Risk levels", "checks": "Checks", "safety": "Safety details",
        "download_json": "All packages · JSON", "download_admin": "Admin summary · JSON",
        "download_index": "Index · CSV", "download_client": "All recommendations · CSV",
        "download_partner": "Partners · CSV", "download_plan": "Plans · CSV",
        "download_risk": "Risk levels · CSV", "download_checks": "Checks · CSV",
        "download_manifest": "Manifest · JSON", "preview_only": "Preview only",
        "no_files": "No files written.", "no_live": "No live changes.",
        "no_report": "Build a preview in Subscriber Intelligence or paste its JSON above.",
        "ledger": "Include ledger history", "no_ledger": "No matching ledger. Historical results are unavailable.",
        "report": "Download report · TXT", "rows": "Selections · CSV", "history": "Ledger · CSV",
        "blocked": "No export. Check the workspace, active profiles and full source reports. Rebuild edited or blocked reports.",
        "expired": "At least one price or selection no longer qualifies. Refresh the source before using it.",
        "privacy": "These downloads combine all selected subscribers. Keep them private.",
        "review": "Check these results before sharing. Missing values stay unavailable.",
        "changed": "Sources changed. Rebuild to see current results.",
    },
    "es": {
        "title": "Exportación de informes",
        "caption": "Elige a un suscriptor y revisa su informe antes de descargarlo. No hay envíos automáticos.",
        "workspace_id": "ID del espacio de trabajo", "run": "Preparar informes",
        "advanced": "Usar informes guardados o limitar la lista de destinatarios",
        "help": "Deja las entradas vacías para usar esta sesión. Puedes pegar los archivos JSON completos del mismo espacio de trabajo.",
        "intelligence_json": "JSON de análisis por suscriptor", "ledger_json": "JSON del historial de suscriptores",
        "profiles_csv": "CSV opcional de identificadores con el encabezado subscriber_id",
        "summary": "Resumen de exportación", "admin": "Solo administración · Todos los destinatarios",
        "packages": "Destinatario", "index": "Índice", "partners": "Resumen de socios",
        "plans": "Planes", "risks": "Niveles de riesgo", "checks": "Comprobaciones", "safety": "Seguridad",
        "download_json": "Todos los paquetes · JSON", "download_admin": "Resumen administrativo · JSON",
        "download_index": "Índice · CSV", "download_client": "Todas las recomendaciones · CSV",
        "download_partner": "Socios · CSV", "download_plan": "Planes · CSV", "download_risk": "Niveles de riesgo · CSV",
        "download_checks": "Comprobaciones · CSV", "download_manifest": "Manifiesto · JSON",
        "preview_only": "Solo vista previa", "no_files": "No se guardaron archivos.", "no_live": "Sin cambios en vivo.",
        "no_report": "Crea un análisis por suscriptor o pega su archivo JSON arriba.",
        "ledger": "Incluir historial", "no_ledger": "Sin historial correspondiente. No hay resultados históricos disponibles.",
        "report": "Descargar informe · TXT", "rows": "Selecciones · CSV", "history": "Historial · CSV",
        "blocked": "No se puede exportar. Revisa el espacio, los perfiles activos y los informes completos. Vuelve a generar los informes modificados o bloqueados.",
        "expired": "Al menos una cuota o selección ya no cumple los requisitos. Actualiza los datos antes de usarla.",
        "privacy": "Estas descargas reúnen a todos los suscriptores seleccionados. Mantenlas privadas.",
        "review": "Revisa los resultados antes de compartirlos. Los datos faltantes quedan sin valor.",
        "changed": "Cambiaron los datos. Vuelve a preparar los informes.",
    },
}


def t(key: str) -> str:
    return TEXT[LANG][key]


def _session_json(key: str, workspace: str) -> str:
    value = st.session_state.get(key) or {}
    if not isinstance(value, dict) or value.get("workspace_id") != workspace:
        return ""
    return json.dumps(value)


def _clear_inputs():
    for key in ("intelligence_json", "ledger_json", "profiles_csv", "include_ledger"):
        st.session_state.pop("subscriber_export_" + key, None)
    st.session_state.pop(REPORT_KEY, None)


def _download(label, data, filename, mime):
    # The pinned owner build can recheck quotes on click, even after an idle tab.
    # Older Streamlit installations only accept bytes at render time.
    if not hasattr(st, "App"):
        data = data()
    st.download_button(t(label), data, file_name=filename, mime=mime, key=f"{label}_{filename}")


st.title(t("title"))
st.caption(t("caption"))
workspace_id = st.text_input(
    t("workspace_id"),
    value=st.session_state.get("aba_subscriber_workspace", st.session_state.get("aba_test_window_id", "test_01")),
    key="subscriber_export_workspace_id", on_change=_clear_inputs,
).strip()
if workspace_id != normalize_workspace_id(workspace_id):
    st.session_state.pop(REPORT_KEY, None)
    st.error("Usa un ID válido en minúsculas." if LANG == "es" else "Use a valid lowercase workspace ID.")
    st.stop()
with st.expander(t("advanced")):
    st.caption(t("help"))
    intelligence_json = st.text_area(t("intelligence_json"), key="subscriber_export_intelligence_json")
    ledger_json = st.text_area(t("ledger_json"), key="subscriber_export_ledger_json")
    profiles_csv = st.text_area(t("profiles_csv"), key="subscriber_export_profiles_csv")

intelligence = intelligence_json.strip() or _session_json("subscriber_intelligence_report", workspace_id)
ledger = ledger_json.strip() or _session_json("subscriber_ledger_report", workspace_id)
if ledger and not st.checkbox(t("ledger"), value=True, key="subscriber_export_include_ledger"):
    ledger = ""
saved = st.session_state.get("aba_subscriber_profiles", {}).get(workspace_id)
sources = (workspace_id, intelligence, ledger, profiles_csv)
source_hash = stable_hash("sources", [sources, saved])
build = partial(build_subscriber_export_center_from_text, *sources, current_profiles=saved)
if not intelligence:
    st.info(t("no_report"))
    st.page_link("pages/subscriber_intelligence.py", label="Análisis por suscriptor" if LANG == "es" else "Subscriber Intelligence")
clicked = st.button(t("run"), key="subscriber_export_run", type="primary", disabled=not intelligence)
if not clicked and st.session_state.get("subscriber_export_sources") != source_hash:
    if st.session_state.pop(REPORT_KEY, None):
        st.info(t("changed"))
if not clicked and not st.session_state.get(REPORT_KEY):
    st.stop()

# Revalidate on every rerun, including language and recipient changes.
report = build()
st.session_state[REPORT_KEY] = report
st.session_state["subscriber_export_sources"] = source_hash
if report["export_status"] == BLOCKED:
    st.error(t("blocked"))
    st.json(report["errors"])
    st.stop()

names = {p["subscriber_id"]: p["subscriber_name"] for p in report["export_packages"]}
recipient = st.selectbox(
    t("packages"), list(names), format_func=lambda sid: f"{names[sid]} ({sid})",
    key=f"subscriber_export_recipient_{source_hash}",
)
package = subscriber_package(report, recipient)
if package["rejected_count"]:
    st.warning(t("expired"))
if not package["has_ledger"]:
    st.caption(t("no_ledger"))
elif report["export_status"] != READY:
    st.caption(t("review"))

with st.container(border=True):
    st.text(export_subscriber_text(report, recipient, LANG))
    suffix = f'{sanitize_filename(recipient)[:48]}_{package["package_id"][-10:]}'
    _download("report", lambda: export_subscriber_text(build(), recipient, LANG),
              f"aba_{suffix}_{LANG}.txt", "text/plain")
    if package["client_safe_rows"]:
        _download("rows", lambda: csv_from_rows(subscriber_package(build(), recipient)["client_safe_rows"]),
                  f"aba_selections_{suffix}.csv", "text/csv")
    if package["has_ledger"]:
        _download("history", lambda: csv_from_rows(package["ledger_rows"]),
                  f"aba_ledger_{suffix}.csv", "text/csv")

with st.expander(t("admin")):
    st.warning(t("privacy"))
    st.dataframe(report["package_index_rows"], hide_index=True)
    st.json(report["admin_dashboard_summary"])
    st.caption(t("checks"))
    st.json(report["export_checks"], expanded=False)
    st.json(report["safety_gates"], expanded=False)
    for label, exporter, extension in (
        ("download_json", export_subscriber_export_center_json, "json"),
        ("download_admin", export_admin_dashboard_json, "json"),
        ("download_index", export_package_index_csv, "csv"),
        ("download_client", export_client_safe_rows_csv, "csv"),
        ("download_partner", export_partner_summary_csv, "csv"),
        ("download_plan", export_plan_distribution_csv, "csv"),
        ("download_risk", export_risk_distribution_csv, "csv"),
        ("download_checks", export_export_checks_csv, "csv"),
        ("download_manifest", export_export_manifest_json, "json"),
    ):
        _download(label, lambda fn=exporter: fn(build()), f'aba_admin_{label}_{report["export_hash"][-10:]}.{extension}',
                  "text/csv" if extension == "csv" else "application/json")
