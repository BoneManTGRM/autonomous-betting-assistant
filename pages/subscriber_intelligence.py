"""Local subscriber manager and workspace-bound market previews."""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from autonomous_betting_agent.security import MAX_UPLOAD_BYTES
from autonomous_betting_agent.subscriber_backup import create_backup, read_backup
from autonomous_betting_agent.subscriber_exposure import LEDGERS, active_ledger
from autonomous_betting_agent.commercial_platform_tools import normalize_workspace_id
from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.local_access import require_streamlit_access
from autonomous_betting_agent.subscriber_intelligence import (
    BLOCKED, FAIL, MARKET_HEADER, build_subscriber_intelligence_from_text, export_admin_summary_json,
    export_personalized_rows_csv, export_profiles_csv, export_subscriber_checks_csv,
    export_subscriber_intelligence_json, export_subscriber_manifest_json,
    export_subscriber_reports_json, import_profiles, normalize_profile, stable_hash, validate_profiles,
)

st.set_page_config(page_title="Subscriber Intelligence", layout="wide")
LANG = render_app_sidebar("subscriber_intelligence", language_key="subscriber_intelligence_language")
require_streamlit_access(st, allow_roles={"admin"})
REPORT_KEY = "subscriber_intelligence_report"
PROFILES_KEY = "aba_subscriber_profiles"
EXPORT_KEY = "subscriber_export_center_report"
PROFILE_TEMPLATE = (
    "subscriber_id,name,enabled,bankroll,risk_level,sportsbooks,preferred_sports,preferred_bet_types,"
    "max_daily_bets,max_stake_per_bet,parlay_preference,profit_goal,avoid_list,plan,partner\n"
    "example,Demo,false,0,conservative,caliente;playdoit,tennis,moneyline,0,0,single,0,,starter,direct\n"
)
PAGE_CONTRACT_FIELDS = (
    "schema_version", "workspace_id", "subscriber_run_id", "subscriber_hash", "mode",
    "subscriber_status", "subscriber_count", "enabled_subscriber_count", "market_row_count",
    "admin_summary", "profiles", "personalized_rows", "subscriber_reports", "subscriber_checks",
    "safety_gates", "preview_only", "files_written", "live_changes",
)
TEXT = {
    "en": {
        "title": "Subscriber Intelligence", "caption": "Manage local profiles and review the same markets for each subscriber.",
        "workspace_id": "Workspace ID", "profiles": "Subscriber profiles", "profiles_csv": "Paste profiles CSV",
        "optimizer_json": "Paste Market Optimizer JSON", "market_csv": "Paste market CSV", "run": "Build subscriber preview",
        "summary": "Summary", "admin": "Admin downloads · all subscribers", "rows": "Market decisions",
        "reports": "Subscriber reports", "checks": "Validation checks", "safety": "Safety details",
        "download_json": "Full preview JSON", "download_profiles": "Save profiles CSV", "download_rows": "All rows CSV",
        "download_reports": "All reports JSON", "download_admin": "Summary JSON", "download_checks": "Checks CSV",
        "download_manifest": "Manifest JSON", "preview_only": "Preview only", "no_files": "No automatic file writes.",
        "no_live": "No wagers or payments.", "no_report": "Add an enabled profile and choose market data to begin.",
    },
    "es": {
        "title": "Análisis por suscriptor", "caption": "Administra perfiles locales y evalúa los mismos mercados para cada suscriptor.",
        "workspace_id": "ID del espacio de trabajo", "profiles": "Perfiles de suscriptores", "profiles_csv": "Pega el CSV de perfiles",
        "optimizer_json": "Pega el JSON del optimizador", "market_csv": "Pega el CSV de mercados", "run": "Generar vista previa",
        "summary": "Resumen", "admin": "Descargas de administración · todos los suscriptores", "rows": "Decisiones por mercado",
        "reports": "Informes por suscriptor", "checks": "Validación", "safety": "Controles de seguridad",
        "download_json": "Vista completa en JSON", "download_profiles": "Guardar perfiles en CSV", "download_rows": "Todas las filas en CSV",
        "download_reports": "Todos los informes en JSON", "download_admin": "Resumen en JSON", "download_checks": "Validación en CSV",
        "download_manifest": "Manifiesto en JSON", "preview_only": "Solo vista previa", "no_files": "No se guardan archivos automáticamente.",
        "no_live": "Sin apuestas ni pagos.", "no_report": "Agrega un perfil activo y elige los datos de mercado para comenzar.",
    },
}


def t(key):
    return TEXT[LANG][key]


def tr(en, es):
    return es if LANG == "es" else en


def invalidate():
    for key in (REPORT_KEY, EXPORT_KEY, "subscriber_source_fingerprint"):
        st.session_state.pop(key, None)


def save_profiles(updated):
    errors = [f"{row['check_id']} {row['details']}" for row in validate_profiles(updated) if row["status"] == FAIL]
    if errors:
        st.error(tr("Check these fields", "Revisa estos campos") + " · " + ", ".join(errors[:5]))
        return
    invalidate()
    st.session_state[PROFILES_KEY][workspace] = updated
    st.session_state["subscriber_saved"] = True
    st.rerun()


def profile_editor():
    options = [""] + [p["subscriber_id"] for p in profiles]
    selected = st.selectbox(tr("Edit or add", "Editar o agregar"), options,
                            format_func=lambda value: value or tr("New subscriber", "Nuevo suscriptor"),
                            key=f"sub_select_{workspace}")
    current = next((p for p in profiles if p["subscriber_id"] == selected), {})
    # Scope form fields to a single saved revision. Unsaved values must never follow a switch.
    prefix = f"sub_{workspace}_{current.get('profile_hash', len(profiles))}_"
    with st.form(prefix + "editor"):
        left, right = st.columns(2)
        sid = left.text_input("ID", value=selected, disabled=bool(selected), key=prefix + "id")
        name = right.text_input(tr("Name", "Nombre"), value=current.get("name", ""), key=prefix + "name")
        enabled = st.checkbox(tr("Enabled", "Activo"), value=current.get("enabled", True), key=prefix + "enabled")
        left, right = st.columns(2)
        bank = left.number_input(tr("Bankroll", "Capital"), min_value=0.0, value=current.get("bankroll", 0.0), key=prefix + "bank")
        risks = ["conservative", "balanced", "aggressive"]
        risk = right.selectbox(tr("Risk", "Riesgo"), risks, index=risks.index(current.get("risk_level", "balanced")),
                               format_func=lambda v: tr(v.title(), {"conservative": "Conservador", "balanced": "Equilibrado", "aggressive": "Agresivo"}[v]),
                               key=prefix + "risk")
        left, right = st.columns(2)
        limit = left.number_input(tr("Daily pick limit", "Límite diario de selecciones"),
                                  min_value=0, value=current.get("max_daily_bets", 3), key=prefix + "limit")
        cap = right.number_input(tr("Maximum stake per pick", "Monto máximo por selección"),
                                 min_value=0.0, value=current.get("max_stake_per_bet", 0.0), key=prefix + "cap")
        st.caption(tr("Separate lists with commas. Zero limits allow review only.",
                      "Separa las listas con comas. Los límites en cero solo permiten revisar."))
        updates = {}
        for field, label in (
            ("sportsbooks", tr("Accessible sportsbooks (required)", "Casas de apuestas disponibles (obligatorio)")),
            ("preferred_sports", tr("Sports · blank for all", "Deportes · vacío para todos")),
            ("preferred_bet_types", tr("Markets · blank for all", "Mercados · vacío para todos")),
            ("avoid_list", tr("Avoid these terms", "Evitar estos términos")),
        ):
            updates[field] = st.text_input(label, value=", ".join(current.get(field, [])), key=prefix + field)
        left, right = st.columns(2)
        prefs = ["single", "both", "parlay"]
        pref = left.selectbox(tr("Preference", "Preferencia"), prefs, index=prefs.index(current.get("parlay_preference", "single")),
                              format_func=lambda v: {"single": tr("Singles", "Simples"), "both": tr("Both", "Ambas"),
                                                     "parlay": tr("Parlays only", "Solo combinadas")}[v],
                              key=prefix + "preference")
        goal = right.number_input(tr("Goal · reference only", "Objetivo · solo de referencia"), min_value=0.0,
                                  value=current.get("profit_goal", 0.0), key=prefix + "goal")
        st.caption(tr("Parlays remain research only. Goals never increase stake sizes.",
                      "Las combinadas son solo para investigación. El objetivo no aumenta los montos."))
        if st.form_submit_button(tr("Save profile", "Guardar perfil")):
            updated = normalize_profile(dict(current, **updates, subscriber_id=sid, name=name, enabled=enabled,
                                             bankroll=bank, max_daily_bets=limit, max_stake_per_bet=cap,
                                             risk_level=risk, parlay_preference=pref, profit_goal=goal))
            saved = [updated if p["subscriber_id"] == selected else p for p in profiles]
            save_profiles(saved if selected else saved + [updated])


def profile_import():
    st.download_button(tr("CSV template", "Plantilla CSV"), PROFILE_TEMPLATE, "aba_profiles.csv", "text/csv")
    file = st.file_uploader(tr("Choose profiles CSV", "Elegir CSV de perfiles"), type=["csv"], key=f"sub_upload_{workspace}", max_upload_size=10)
    pasted = st.text_area(t("profiles_csv"), key=f"subscriber_intelligence_profiles_csv_{workspace}")
    update = st.checkbox(tr("Update matching IDs", "Actualizar los ID coincidentes"), key=f"sub_update_{workspace}")
    if st.button(tr("Import profiles", "Importar perfiles"), key="sub_import"):
        if file is not None and pasted.strip():
            st.error(tr("Use one CSV source.", "Elige una sola fuente CSV."))
            return
        try:
            incoming = import_profiles(file.getvalue().decode("utf-8-sig") if file is not None else pasted, workspace)
        except ValueError as exc:
            st.error(tr("Import failed. Check the CSV.", "Error de importación. Revisa el CSV.") + f" {exc}")
            return
        by_id = {p["subscriber_id"]: p for p in profiles}
        for value in incoming:
            if value["subscriber_id"] in by_id and not update:
                st.error(tr("ID already exists. Select update to replace it.", "Este ID ya existe. Marca actualizar para reemplazarlo."))
                return
            by_id[value["subscriber_id"]] = value
        save_profiles(list(by_id.values()))


def workspace_backup():
    st.caption(tr(
        "Private, unencrypted JSON. Includes all profiles and the active subscriber ledger for this workspace. Restore only your own copies. No prices from previews, logins or proof records are saved.",
        "JSON privado sin cifrar. Incluye todos los perfiles y el historial activo de este espacio. Usa solo tus propios respaldos. No guarda vistas previas, credenciales ni registros de prueba."))
    if profiles or ledger:
        try:
            data = create_backup(workspace, profiles, ledger)
        except ValueError:
            st.warning(tr("Backup unavailable. Check for sensitive fields, invalid rows or more than 10 MB of data.",
                          "No se pudo crear el respaldo. Revisa los campos sensibles, los registros y el límite de 10 MB."))
        else:
            st.download_button(tr("Download private backup", "Descargar respaldo privado"), data,
                               f"aba_private_{workspace}.json", "application/json", key="sub_download_backup")
    file = st.file_uploader(tr("Restore from JSON", "Restaurar desde JSON"), type=["json"],
                            key=f"sub_restore_{workspace}", max_upload_size=10)
    if file is None:
        return
    try:
        if file.size > MAX_UPLOAD_BYTES:
            raise ValueError
        restored, history = read_backup(workspace, file.getvalue())
    except ValueError:
        st.error(tr("Invalid backup. Check the workspace ID, file contents and size. Nothing changed.",
                    "Respaldo no válido. Revisa el ID del espacio, el contenido y el tamaño. No hubo cambios."))
        return
    st.caption(f"{t('profiles')} · {len(restored)}   /   " + tr("Ledger rows", "Registros") +
               f" · {(history or {}).get('ledger_row_count', 0)}")
    replace = bool(profiles or ledger)
    if replace:
        st.warning(tr("Restoring replaces all profiles and the entire subscriber ledger in this workspace. Save the current backup first.",
                      "La restauración sustituye todos los perfiles y el historial del espacio. Guarda primero el respaldo actual."))
    label = (tr("Replace profiles and ledger", "Sustituir perfiles e historial") if replace else
             tr("Restore workspace", "Restaurar espacio"))
    if st.button(label, key=f"sub_restore_apply_{workspace}_{file.file_id}"):
        invalidate()
        profile_map[workspace] = restored
        if history is None:
            ledger_map.pop(workspace, None)
        else:
            ledger_map[workspace] = history
        for key in ("subscriber_ledger_report", "subscriber_ledger_scope", "subscriber_ledger_input_hash",
                    "subscriber_ledger_active_workspace", "subscriber_export_sources"):
            st.session_state.pop(key, None)
        st.session_state["subscriber_restored"] = True
        st.rerun()


def market_input():
    auto = st.session_state.get("market_optimizer_preview_report") or {}
    available = auto.get("workspace_id") == workspace and bool(auto.get("market_hunter_rows"))
    labels = {"auto": tr("Current optimizer", "Optimizador actual"), "csv": tr("Market CSV", "CSV de mercados"),
              "json": tr("Optimizer JSON", "JSON del optimizador")}
    mode = st.radio(tr("Market source", "Fuente de mercados"), list(labels), format_func=labels.get,
                    horizontal=True, key=f"sub_mode_{workspace}")
    if mode == "auto":
        if available:
            st.caption(f"{auto.get('market_row_count', 0)} " + tr("markets", "mercados") + f" · {auto.get('generated_at_utc', '')}")
            return json.dumps(auto), ""
        st.info(tr("Run Market Optimizer for this workspace or choose CSV or JSON.",
                   "Ejecuta el optimizador en este espacio o elige CSV o JSON."))
        st.page_link("pages/market_optimizer.py", label=tr("Open Market Optimizer", "Abrir optimizador de mercados"))
        return "", ""
    if mode == "json":
        return st.text_area(t("optimizer_json"), key=f"subscriber_intelligence_optimizer_json_{workspace}"), ""
    st.download_button(tr("Market CSV template", "Plantilla CSV de mercados"), MARKET_HEADER, "aba_markets.csv", "text/csv")
    st.caption(tr("Use UTC timestamps, a future event and a quote less than 15 minutes old. For manual quotes, only attest prices you verified.",
                  "Usa fechas UTC, un evento futuro y una cuota de hace menos de 15 minutos. Confirma solo las cuotas que verificaste."))
    st.code("source_mode=manual_verified · verification_method=manual · manual_attestation=true", language=None)
    return "", st.text_area(t("market_csv"), key=f"subscriber_intelligence_market_csv_{workspace}")


def reason_label(value):
    return ({"check subscriber ID capitalization": "Verifica mayúsculas y minúsculas del ID de suscriptor",
             "check ledger event ID and date": "Revisa el ID y la fecha del evento en el historial",
             "pending stake missing": "Falta el monto de un registro pendiente",
             "check unresolved ledger result": "Verifica el resultado pendiente en el historial",
             "check pending stakes": "Verifica los montos pendientes",
             "event already in ledger": "El evento ya está en el historial",
             "max daily bet limit": "Límite diario alcanzado",
             "subscriber bankroll exhausted": "Capital disponible insuficiente",
             "stake limit reached": "Límite de monto alcanzado",
             "eligible": "Cumple los criterios",
             "unverified combination": "Solo análisis. Falta una cuota exacta o un modelo conjunto validado.",
             "parlay only; single excluded": "Solo parlays. Se excluyen apuestas individuales.",
             "subscriber avoid-list match": "Término excluido por el suscriptor",
             "risk level not allowed": "Nivel de riesgo no permitido",
             "sport not preferred": "Deporte fuera de las preferencias",
             "sportsbook unavailable to subscriber": "Casa no disponible para el suscriptor",
             "bet type not preferred": "Mercado fuera de las preferencias",
             "better or equivalent subscriber quote": "Ya hay una cuota igual o mejor",
             "another selection for this event ranked higher": "Hay una selección mejor clasificada para este evento",
             }.get(value, value) if LANG == "es" else value)


def display_table(data, fields):
    labels = {
        "subscriber_id": "ID", "name": "Nombre", "enabled": "Activo", "risk_level": "Riesgo",
        "sportsbooks": "Casas", "max_daily_bets": "Límite diario", "max_stake_per_bet": "Monto máximo",
        "personal_action": "Decisión", "event": "Evento", "market_type": "Mercado", "selection": "Selección",
        "sportsbook": "Casa", "decimal_odds": "Cuota", "model_probability": "Prob. del modelo",
        "implied_probability": "Prob. implícita", "ev": "VE", "risk_label": "Riesgo", "recommended_stake": "Monto",
        "event_day": "Día del evento", "recorded": "Registradas", "in_preview": "En esta vista", "remaining": "Restantes",
        "filter_reason": "Motivo", "expires_at_utc": "Vence (UTC)", "minimum_playable_odds": "Cuota mínima",
    }
    table = pd.DataFrame(data).filter(items=fields)
    if LANG == "es":
        if "selection" in table:
            table["selection"] = [r.get("selection_es") or r["selection"] for r in data]
        if "filter_reason" in table:
            table["filter_reason"] = table["filter_reason"].map(reason_label)
        if "personal_action" in table:
            table["personal_action"] = table["personal_action"].replace({
                "NO BET": "No apostar", "BET": "Apta", "WATCH": "Observar", "WAIT FOR BETTER ODDS": "Esperar mejor cuota",
            })
        for risk in ("risk_level", "risk_label"):
            if risk in table:
                table[risk] = table[risk].replace({
                    "conservative": "Conservador", "balanced": "Equilibrado", "aggressive": "Agresivo",
                    "LOW": "Bajo", "MEDIUM": "Medio", "HIGH": "Alto",
                })
        table = table.rename(columns=labels)
    else:
        table = table.rename(columns=lambda field: field.replace("_", " ").capitalize() if field != "ev" else "EV")
    st.dataframe(table, hide_index=True)


def show_report(report, rebuild):
    if report["subscriber_status"] == BLOCKED:
        st.error(tr("Preview blocked. Check the data and workspace.", "Vista previa bloqueada. Revisa los datos y el espacio."))
        st.dataframe([row for row in report["subscriber_checks"] if row["status"] == FAIL], hide_index=True)
        return
    st.subheader(t("reports"))
    first, second, third = st.columns(3)
    first.metric(tr("Enabled", "Activos"), report["enabled_subscriber_count"])
    second.metric(tr("Markets", "Mercados"), report["market_row_count"])
    third.metric(tr("Qualified rows", "Filas aptas"), report["admin_summary"]["total_bet_recommendations"])
    reports = {item["subscriber_id"]: item for item in report["subscriber_reports"]}
    selected = st.selectbox(tr("Review a subscriber", "Revisar un suscriptor"), list(reports),
                            format_func=lambda sid: f"{reports[sid]['subscriber_name']} · {sid}",
                            key=f"sub_result_{workspace}")
    person = reports[selected]
    limits = person["exposure"]
    if limits["review_reason"]:
        st.warning(tr("Review only", "Solo revisión") + " · " + reason_label(limits["review_reason"]))
    elif ledger:
        with st.container(border=True):
            amounts = st.columns(3)
            for column, label, field in zip(amounts, (
                tr("Pending stake", "Monto pendiente"), tr("Available", "Disponible"),
                tr("After preview", "Después de la vista")),
                ("pending_stake", "available_before_preview", "available_after_preview")):
                column.metric(label, f"{limits[field]:,.2f}")
            if limits["event_days"]:
                display_table(limits["event_days"], ["event_day", "recorded", "in_preview", "remaining"])
    if not person["bet_count"]:
        st.info(tr("NO BET · No eligible price and selection for this profile.",
                   "SIN APUESTA · Ninguna selección y cuota cumple los requisitos del perfil."))
    rows = person["recommendations"]
    columns = ["personal_action", "event", "market_type", "selection", "sportsbook", "decimal_odds",
               "model_probability", "implied_probability", "ev", "risk_label", "recommended_stake", "minimum_playable_odds",
               "expires_at_utc", "filter_reason"]
    if rows:
        display_table(rows, columns)
    st.page_link("pages/subscriber_export_center.py", label=tr("Create individual reports", "Generar informes individuales"))
    st.page_link("pages/subscriber_ledger.py", label=tr("Review subscriber results", "Revisar resultados por suscriptor"))
    with st.expander(t("admin")):
        st.caption(tr("Contains private profile data. For operator use only.",
                      "Incluye datos privados. Solo para la persona que administra los perfiles."))
        suffix = f"{workspace}_{report['subscriber_hash'][-10:]}"
        for label, exporter, ext in (
            ("download_json", export_subscriber_intelligence_json, "json"),
            ("download_rows", export_personalized_rows_csv, "csv"),
            ("download_reports", export_subscriber_reports_json, "json"),
            ("download_admin", export_admin_summary_json, "json"),
            ("download_checks", export_subscriber_checks_csv, "csv"),
            ("download_manifest", export_subscriber_manifest_json, "json"),
        ):
            # Capture immutable inputs. Recheck prices on click where deferred downloads are available.
            data = (lambda fn=exporter: fn(rebuild())) if hasattr(st, "App") else exporter(report)
            st.download_button(t(label), data, f"aba_{label}_{suffix}.{ext}",
                               "text/csv" if ext == "csv" else "application/json", on_click="ignore")
        st.json({field: report.get(field) for field in PAGE_CONTRACT_FIELDS if field not in
                 {"profiles", "personalized_rows", "subscriber_reports"}})


st.title(t("title"))
st.caption(t("caption"))
default = st.session_state.get("aba_subscriber_workspace", st.session_state.get("aba_test_window_id", "test_01"))
workspace = st.text_input(t("workspace_id"), value=default, key="subscriber_intelligence_workspace_id").strip()
if workspace != normalize_workspace_id(workspace):
    invalidate()
    st.error(tr("Use a lowercase workspace ID of up to 48 letters, digits, hyphens or underscores.",
                "Usa un ID de hasta 48 letras minúsculas, dígitos, guiones o guiones bajos."))
    st.stop()
if workspace != default:
    invalidate()
st.session_state["aba_subscriber_workspace"] = workspace
profile_map = st.session_state.setdefault(PROFILES_KEY, {})
ledger_map = st.session_state.setdefault(LEDGERS, {})
profiles = profile_map.get(workspace, [])
ledger = active_ledger(st.session_state, workspace)
if st.session_state.pop("subscriber_restored", False):
    st.success(tr("Workspace restored. Rebuild the preview with current prices.",
                  "Espacio restaurado. Vuelve a generar la vista previa con cuotas actuales."))
st.subheader(t("profiles"))
st.caption(tr("Save a private backup before closing. A refresh can clear this session.",
              "Guarda un respaldo privado antes de cerrar. Actualizar la página puede borrar la sesión."))
if st.session_state.pop("subscriber_saved", False):
    st.success(tr("Profile list updated.", "Lista de perfiles actualizada."))
profile_csv = export_profiles_csv({"profiles": profiles, "workspace_id": workspace})
if profiles:
    display_table(profiles, [
        "subscriber_id", "name", "enabled", "risk_level", "sportsbooks", "max_daily_bets", "max_stake_per_bet"
    ])
    st.download_button(t("download_profiles"), profile_csv, f"aba_profiles_{workspace}.csv", "text/csv")
with st.expander(tr("Add or edit a profile", "Agregar o editar un perfil"), expanded=not profiles):
    profile_editor()
with st.expander(tr("Import profiles", "Importar perfiles")):
    profile_import()
with st.expander(tr("Backup and restore", "Respaldar y restaurar")):
    workspace_backup()
st.subheader(t("rows"))
if ledger:
    st.caption(tr("Recorded activity", "Actividad registrada") + f" · {ledger['ledger_row_count']} " +
               tr("rows. Limits count entries by event date in Mexico City. Pending stakes reduce available funds across dates.",
                  "registros. Los límites usan la fecha del evento en la Ciudad de México. Los montos pendientes reducen el capital disponible en todas las fechas."))
else:
    st.caption(tr("No ledger loaded. Limits apply to this preview only. Add recorded activity to check across previews.",
                  "Sin historial cargado. Los límites se aplican solo a esta vista. Agrega tus registros para incluir la actividad anterior."))
st.page_link("pages/subscriber_ledger.py", label=tr("Manage recorded activity", "Administrar actividad registrada"))
optimizer_json, market_csv = market_input()
fingerprint = stable_hash("source", [workspace, profile_csv, optimizer_json, market_csv, (ledger or {}).get("ledger_hash")])
if fingerprint != st.session_state.get("subscriber_source_fingerprint"):
    invalidate()
ready = any(p["enabled"] for p in profiles) and bool(optimizer_json.strip() or market_csv.strip())
if not ready:
    st.caption(t("no_report"))
run = st.button(t("run"), key="subscriber_intelligence_run", type="primary", disabled=not ready)
if ready and (run or REPORT_KEY in st.session_state):
    # Recheck event starts and quote expiry on every rerun, including language changes.
    previous = st.session_state.pop(REPORT_KEY, {})
    st.session_state.pop("subscriber_source_fingerprint", None)
    try:
        def rebuild():
            # Check live references even for a deferred admin download from a previous render.
            if profile_map.get(workspace) != profiles or ledger_map.get(workspace) is not ledger:
                raise ValueError("Subscriber data changed")
            return build_subscriber_intelligence_from_text(workspace, profile_csv, optimizer_json, market_csv,
                                                           ledger_report=ledger)

        result = rebuild()
    except (TypeError, ValueError, OverflowError, RecursionError):
        invalidate()
        st.error(tr("Invalid input. Review the selected source.", "Datos no válidos. Revisa la fuente seleccionada."))
        st.stop()
    if run or previous.get("subscriber_hash") != result["subscriber_hash"]:
        st.session_state.pop(EXPORT_KEY, None)
    if result["subscriber_status"] != BLOCKED:
        st.session_state[REPORT_KEY] = result
        st.session_state["subscriber_source_fingerprint"] = fingerprint
    show_report(result, rebuild)
st.caption(" ".join(t(k) for k in ("preview_only", "no_files", "no_live")))
