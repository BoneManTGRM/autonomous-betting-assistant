"""Session-scoped price review and handoff to Subscriber Intelligence."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import partial
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from autonomous_betting_agent.commercial_platform_tools import normalize_workspace_id
from autonomous_betting_agent.market_optimizer_preview import (
    NO_PLAY,
    build_market_optimizer_preview_from_text,
    csv_from_rows,
    export_avoid_list_csv,
    export_best_books_csv,
    export_chain_builder_csv,
    export_marco_mode_json,
    export_market_hunter_csv,
    export_market_optimizer_json,
    export_market_optimizer_manifest_json,
    parse_csv_text,
    stable_hash,
)
from autonomous_betting_agent.market_quote import MAX_AGE
from autonomous_betting_agent.row_normalizer import ALIASES, clean_key, result_status, safe_text
from autonomous_betting_agent.security import MAX_UPLOAD_BYTES
from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.subscriber_intelligence import MARKET_HEADER

st.set_page_config(page_title="Market Optimizer", layout="wide")
LANG = render_app_sidebar("market_optimizer", language_key="market_optimizer_language")
REPORT_KEY = "market_optimizer_preview_report"
SOURCE_KEY = "market_optimizer_source_key"
DRAFT_KEY = "market_optimizer_draft"
ROW_SOURCE_KEYS = ("pro_predictor_latest_rows", "odds_lock_pro_candidate_rows", "fresh_odds_slate_builder_rows")
HISTORY_SOURCE_KEYS = ("odds_lock_pro_locked_rows", "public_proof_dashboard_refresh_rows")
WORKSPACE_FIELDS = {"workspace_id", "workspace", "test_window_id", "aba_test_window_id"}
PAGE_CONTRACT_FIELDS = (
    "schema_version", "workspace_id", "optimizer_id", "optimizer_hash", "mode", "market_row_count",
    "history_row_count", "playable_count", "watch_count", "wait_count", "no_play_count", "market_hunter_rows",
    "best_book_rows", "chain_builder_rows", "avoid_list", "marco_mode", "safety_gates", "preview_only",
    "files_written", "live_changes",
)
TEXT = {
    "en": {
        "title": "Market Optimizer",
        "caption": "Compare prices for the same selection, then check availability for each subscriber.",
        "workspace_id": "Workspace ID", "bankroll": "Preview bankroll (units)",
        "bad_workspace": "Use up to 48 lowercase letters, numbers, hyphens or single underscores for the workspace ID.",
        "market_source": "Market source", "history_source": "History source",
        "manual": "Enter prices or paste CSV", "upload": "Upload CSV", "manual_history": "None or paste CSV",
        "pro_predictor_latest_rows": "Pro Predictor", "odds_lock_pro_candidate_rows": "Odds Lock Pro",
        "fresh_odds_slate_builder_rows": "Fresh Odds Slate Builder",
        "odds_lock_pro_locked_rows": "Locked results", "public_proof_dashboard_refresh_rows": "Proof Dashboard",
        "market_csv": "Market rows (CSV)", "history_csv": "Historical results (CSV)",
        "template": "Market CSV template", "format": "CSV format and price verification", "history": "Optional history",
        "how": "Use one row per book and selection. Leave line blank for moneyline. Enter model probability as 0.60 or 60%. Use UTC for the event start and the observed price time.",
        "attest": "Only confirm sports_analysis_supported when independent analysis supports this selection. For a future event, only use manual_verified, manual and true in the last three fields if you personally checked the price less than 15 minutes ago. Never substitute the file creation time.",
        "scope": "Only session sources linked to this workspace appear here. Pasted or uploaded rows without a workspace ID belong to the selected workspace.",
        "run": "Run optimizer preview", "no_report": "Choose a source or enter your market rows to start.",
        "invalid": "Check the CSV headers, row lengths and workspace IDs. Include market and selection columns. Use UTF-8 and up to 10 MB per CSV.",
        "expired": "A price has expired. Refresh the source and run the preview again.",
        "changed": "Inputs changed. Run a new preview before using the results.",
        "summary": "Price review", "hunter": "Markets", "books": "Best prices", "chains": "Parlays",
        "chain_note": "Simultaneous parlays · Research only. The comparison uses up to 24 eligible events. Combined prices are mathematical estimates. No combined quote has been verified.",
        "avoid": "Exclusions", "marco": "Pro view JSON", "safety": "Technical details and safety",
        "playable_count": "Qualified", "watch_count": "Watch", "wait_count": "Wait", "no_play_count": "No bet",
        "next": "Review by subscriber", "snapshot": "Snapshot at", "expires": "Earliest price expiry",
        "empty": "No matching rows.", "downloads": "Download snapshot",
        "download_json": "Optimizer JSON", "download_hunter": "All markets CSV", "download_books": "Book comparison CSV",
        "download_chains": "Combinations CSV", "download_avoid": "Exclusions CSV", "download_marco": "Pro view JSON",
        "download_manifest": "Manifest JSON", "preview_only": "Preview only", "no_files": "No files written.",
        "no_live": "No live changes.",
    },
    "es": {
        "title": "Optimizador de mercados",
        "caption": "Compara cuotas de la misma selección y revisa la disponibilidad para cada suscriptor.",
        "workspace_id": "ID del espacio de trabajo", "bankroll": "Saldo de simulación (unidades)",
        "bad_workspace": "Usa hasta 48 letras minúsculas, números, guiones o guiones bajos individuales para el ID.",
        "market_source": "Origen de los mercados", "history_source": "Origen del historial",
        "manual": "Ingresar cuotas o pegar CSV", "upload": "Subir CSV", "manual_history": "Ninguno o pegar CSV",
        "pro_predictor_latest_rows": "Predictor Pro", "odds_lock_pro_candidate_rows": "Odds Lock Pro",
        "fresh_odds_slate_builder_rows": "Generador de cuotas recientes",
        "odds_lock_pro_locked_rows": "Resultados registrados", "public_proof_dashboard_refresh_rows": "Panel de pruebas",
        "market_csv": "Mercados (CSV)", "history_csv": "Resultados históricos (CSV)",
        "template": "Plantilla CSV de mercados", "format": "Formato del CSV y verificación de cuotas", "history": "Historial opcional",
        "how": "Usa una fila por casa y selección. Para ganador, deja line en blanco. Escribe la probabilidad del modelo como 0.60 o 60%. Usa UTC para el inicio del evento y la hora de observación de la cuota.",
        "attest": "Confirma sports_analysis_supported solo si un análisis independiente respalda la selección. Para un evento futuro, usa manual_verified, manual y true en los últimos tres campos solo si verificaste la cuota personalmente hace menos de 15 minutos. No uses la hora de creación del archivo.",
        "scope": "Solo se muestran fuentes de la sesión vinculadas a este espacio. Las filas pegadas o cargadas sin ID se asignan al espacio seleccionado.",
        "run": "Comparar cuotas", "no_report": "Selecciona una fuente o agrega los mercados para comenzar.",
        "invalid": "Revisa los encabezados, la longitud de las filas y los ID del espacio de trabajo. Incluye mercado y selección. Usa UTF-8 y un máximo de 10 MB por CSV.",
        "expired": "Una cuota venció. Actualiza los datos y repite la comparación.",
        "changed": "Los datos cambiaron. Repite la comparación antes de usar los resultados.",
        "summary": "Revisión de cuotas", "hunter": "Mercados", "books": "Mejores cuotas", "chains": "Combinadas",
        "chain_note": "Parlays simultáneos · Solo análisis. Se comparan hasta 24 eventos elegibles. Las cuotas combinadas son estimaciones matemáticas sin verificación de la casa.",
        "avoid": "Exclusiones", "marco": "Vista profesional JSON", "safety": "Detalles técnicos y seguridad",
        "playable_count": "Aptas", "watch_count": "Observar", "wait_count": "Esperar", "no_play_count": "No apostar",
        "next": "Revisar por suscriptor", "snapshot": "Datos al", "expires": "Primer vencimiento de cuota",
        "empty": "Sin filas para mostrar.", "downloads": "Descargar resultados",
        "download_json": "Optimizador JSON", "download_hunter": "Todos los mercados CSV", "download_books": "Comparación de casas CSV",
        "download_chains": "Combinadas CSV", "download_avoid": "Exclusiones CSV", "download_marco": "Vista profesional JSON",
        "download_manifest": "Manifiesto JSON", "preview_only": "Solo simulación", "no_files": "Sin escritura de archivos.",
        "no_live": "Sin cambios en vivo.",
    },
}


def t(key: str) -> str:
    return TEXT[LANG][key]


def invalidate() -> None:
    # A new run may have the same content hash. Prior scenario inputs
    # belong only to the preview in which they were entered.
    for key in list(st.session_state):
        if key.startswith("sequence_market_optimizer_hash_"):
            st.session_state.pop(key, None)
    for key in (REPORT_KEY, SOURCE_KEY, DRAFT_KEY, "subscriber_intelligence_report", "subscriber_export_center_report"):
        st.session_state.pop(key, None)


def reset_workspace() -> None:
    invalidate()
    for key in ("market_csv", "history_csv", "market_source", "history_source", "upload", "bankroll"):
        st.session_state.pop(f"market_optimizer_{key}", None)


def scoped(row: dict, workspace: str, *, allow_unmarked: bool) -> bool:
    tags = [safe_text(value).lower() for key, value in row.items() if clean_key(key) in WORKSPACE_FIELDS]
    return all(tag == workspace for tag in tags) if tags else allow_unmarked


def session_sources(keys: tuple[str, ...], workspace: str) -> dict[str, str]:
    sources = {}
    for key in keys:
        # Closed results are optional history, not fresh Report Studio picks.
        # Read only the requested history key and enforce workspace checks below.
        if key in HISTORY_SOURCE_KEYS:
            value = st.session_state[key] if key in st.session_state else None
        else:
            value = st.session_state.get(key)
        rows = value.to_dict("records") if isinstance(value, pd.DataFrame) else value
        if not isinstance(rows, (list, tuple)) or not rows or not all(isinstance(row, dict) for row in rows):
            continue
        # Fresh Odds also writes the predictor key. Its rows cannot inherit a prior scan's workspace.
        bound_scan = (
            key == "pro_predictor_latest_rows"
            and safe_text(st.session_state.get("pro_predictor_latest_workspace_id")).lower() == workspace
            and not any("slate_builder_source" in row for row in rows)
        )
        if all(scoped(row, workspace, allow_unmarked=bound_scan) for row in rows):
            sources[key] = csv_from_rows(rows)
    return sources


def validate_csv(data: str, workspace: str, *, history: bool = False) -> str:
    rows = parse_csv_text(data)
    if not rows or not all(scoped(row, workspace, allow_unmarked=True) for row in rows):
        raise ValueError("workspace or rows")
    fields = set(rows[0])
    if history:
        if fields.intersection(ALIASES["result_status"]):
            for row in rows:
                row["result"] = result_status(row)
        elif not fields.intersection({"clv", "closing_line_value", "roi", "profit_units", "unit_profit"}):
            raise ValueError("history header")
    elif not (fields.intersection({"market_type", "market", "bet_type", "selected_market", "type"})
              and fields.intersection({"selection", "pick", "prediction", "selected_pick", "outcome"})):
        raise ValueError("market header")
    return csv_from_rows(rows)


def choose_source(kind: str, sources: dict[str, str], manual: list[str]) -> str:
    options = [*manual, *sources] if kind == "history_source" else [*sources, *manual]
    previous = draft.get(kind)
    index = options.index(previous) if previous in options else 0
    return st.selectbox(t(kind), options, index=index, format_func=t, key=f"market_optimizer_{kind}")


def tr(en: str, es: str) -> str:
    return es if LANG == "es" else en


def append_quote(workspace: str, prefix: str) -> None:
    """Form callback. Only append a complete, explicitly verified observation."""
    state = st.session_state
    invalidate()

    def get(field):
        return state.get(prefix + field)

    status = prefix + "status"
    state[status] = "missing"
    row = {k: safe_text(get(k)) for k in ("event_id", "event", "sport", "selection", "sportsbook", "market_type")}
    if not all(row.values()) or get("decimal_odds") is None or get("percent") is None:
        return
    if (row["market_type"] == "moneyline") != (get("line") is None):
        state[status] = "line"
        return
    if not get("attest") or not get("support"):
        state[status] = "confirm"
        return
    zone = ZoneInfo(get("zone"))
    observed, start = (get(field) for field in ("observed", "start"))
    state[status] = "time"
    if not observed or not start:
        return
    if isinstance(observed, str):
        try:
            observed, start = (datetime.strptime(text, "%Y-%m-%d %H:%M") for text in (observed, start))
        except ValueError:
            return
    now = datetime.now(timezone.utc)
    observed = observed.replace(tzinfo=zone).astimezone(timezone.utc)
    start = start.replace(tzinfo=zone).astimezone(timezone.utc)
    if not now - MAX_AGE < observed <= now < start:
        return
    row.update(
        decimal_odds=get("decimal_odds"), model_probability=get("percent") / 100, line=get("line"),
        sports_analysis_supported=True, event_start_utc=start.isoformat(), price_timestamp=observed.isoformat(),
        source_mode="manual_verified", verification_method="manual", manual_attestation=True,
    )
    previous = state.get("market_optimizer_market_csv", "")
    try:
        rows = parse_csv_text(validate_csv(previous, workspace)) if previous.strip() else []
    except ValueError:
        state[status] = "invalid"
        return
    for field in rows[0] if rows else ["workspace_id"]:
        if clean_key(field) in WORKSPACE_FIELDS:
            row[field] = workspace
    state["market_optimizer_market_csv"] = csv_from_rows([*rows, row])
    state[status] = "added"
    # Preserve the event and selection for book comparisons. Each new quote
    # requires a fresh time and both confirmations, even for the same book.
    for key in ("sportsbook", "decimal_odds", "observed", "attest", "support"):
        state.pop(prefix + key, None)


def quote_form(workspace: str) -> None:
    prefix = f"quote_{workspace}_"
    with st.form(prefix + "form"):
        left, right = st.columns(2)
        left.text_input(tr("Event ID", "ID del evento"), key=prefix + "event_id")
        right.text_input(tr("Sport", "Deporte"), key=prefix + "sport")
        st.text_input(tr("Event", "Evento"), key=prefix + "event")
        left, right = st.columns(2)
        names = {"moneyline": tr("Winner", "Ganador"), "spread": tr("Spread", "Hándicap"), "total": "Total"}
        left.selectbox(tr("Market", "Mercado"), list(names), format_func=names.get, key=prefix + "market_type")
        right.number_input(tr("Line · blank for winner", "Línea · vacía para ganador"), value=None, key=prefix + "line")
        st.text_input(tr("Selection", "Selección"), key=prefix + "selection")
        st.number_input(tr("Model probability (%)", "Probabilidad del modelo (%)"), 0.01, 99.99, value=None, key=prefix + "percent")
        left, right = st.columns(2)
        left.text_input(tr("Sportsbook", "Casa de apuestas"), key=prefix + "sportsbook")
        right.number_input(tr("Decimal price", "Cuota decimal"), min_value=1.001, value=None, step=0.01, format="%.3f", key=prefix + "decimal_odds")
        st.radio(tr("Time zone", "Zona horaria"), ["UTC", "America/Mexico_City"], horizontal=True, key=prefix + "zone")
        for key, label in (("start", tr("Event start", "Inicio del evento")), ("observed", tr("Price observed", "Hora de consulta de la cuota"))):
            if hasattr(st, "datetime_input"):
                st.datetime_input(label, value=None, step=60, key=prefix + key)
            else:
                st.text_input(label + " (YYYY-MM-DD HH:MM)", key=prefix + key)
        st.checkbox(tr("I checked this price at this book.", "Verifiqué esta cuota en esta casa."), key=prefix + "attest")
        st.checkbox(tr("Independent sports analysis supports this selection.", "Un análisis deportivo independiente respalda esta selección."), key=prefix + "support")
        st.form_submit_button(tr("Add price", "Agregar cuota"), on_click=append_quote, args=(workspace, prefix))
    status = st.session_state.pop(prefix + "status", None)
    if status == "added":
        st.success(tr("Price added. Compare another book or run the preview. Edit or remove rows below.",
                      "Cuota agregada. Compara otra casa o ejecuta la simulación. Edita o elimina filas abajo."))
    elif status:
        st.error({
            "invalid": t("invalid"),
            "missing": tr("Complete the event, selection, probability, book and price.", "Completa el evento, selección, probabilidad, casa y cuota."),
            "line": tr("Enter a line only for spreads and totals.", "Ingresa una línea solo para hándicaps y totales."),
            "confirm": tr("Both confirmations are required.", "Se necesitan las dos confirmaciones."),
            "time": tr("Enter a future start and a price observed in the last 15 minutes.", "Ingresa un inicio futuro y una cuota observada en los últimos 15 minutos."),
        }[status])


def price_expiry(report: dict) -> datetime | None:
    return min(
        (datetime.fromisoformat(row["expires_at_utc"].replace("Z", "+00:00"))
         for row in report["market_hunter_rows"] if row["final_action"] != NO_PLAY),
        default=None,
    )


def review_table(rows: list[dict]) -> pd.DataFrame:
    """Lead with decisions and prices. Keep exact export fields in the technical view."""
    labels = {
        "final_action": "Decisión", "event": "Evento", "sport": "Deporte", "event_id": "ID del evento",
        "selection": "Selección", "market_type": "Mercado", "line": "Línea",
        "sportsbook": "Casa", "decimal_odds": "Cuota", "minimum_playable_odds": "Cuota mínima",
        "best_sportsbook": "Mejor casa", "best_decimal_odds": "Mejor cuota", "book_count": "Casas",
        "model_probability": "Prob. del modelo", "implied_probability": "Prob. implícita", "ev": "VE",
        "blockers": "Motivos", "expires_at_utc": "Vence (UTC)", "suggested_stake_units": "Unidades",
        "player": "Jugador", "prop_name": "Estadística", "team": "Equipo",
        "blocked_count": "Excluidas", "row_count": "Filas", "avoid_reasons": "Motivos de exclusión",
        "selections": "Selecciones", "sportsbooks": "Casas", "combined_decimal_odds": "Cuota estimada",
        "weakest_selection": "Selección más débil", "without_weakest_ev": "VE sin esa selección",
        "combined_probability": "Prob. estimada", "combined_ev": "VE estimado",
    }
    table = pd.DataFrame(rows).filter(items=labels).dropna(how="all", axis=1)
    if "final_action" in table:
        table["final_action"] = table["final_action"].replace({"CHAIN PREVIEW": "RESEARCH"})
    if LANG == "es":
        if "final_action" in table:
            table["final_action"] = table["final_action"].replace({
                "PLAYABLE VALUE": "Apta", "NO BET": "No apostar", "WAIT FOR BETTER ODDS": "Esperar mejor cuota",
                "WATCH ONLY": "Observar", "RESEARCH": "Solo análisis", "DO NOT USE": "Descartada",
            })
        return table.rename(columns=labels)
    return table.rename(columns=lambda key: key.replace("_", " ").capitalize() if key != "ev" else "EV")


st.title(t("title"))
st.caption(t("caption"))
left, right = st.columns(2)
workspace_text = left.text_input(
    t("workspace_id"), value=st.session_state.get("aba_subscriber_workspace") or st.session_state.get("aba_test_window_id") or "test_01",
    key="market_optimizer_workspace_id", on_change=reset_workspace,
)
workspace_id = normalize_workspace_id(workspace_text)
if workspace_text.strip() != workspace_id:
    st.error(t("bad_workspace"))
    st.stop()

draft = st.session_state.get(DRAFT_KEY, {})
if draft.get("workspace", workspace_id) != workspace_id:
    reset_workspace()
    draft = {}
bankroll = right.number_input(
    t("bankroll"), min_value=1.0, value=draft.get("bankroll", 1000.0), step=50.0, key="market_optimizer_bankroll",
)
st.caption(t("scope"))
market_sources = session_sources(ROW_SOURCE_KEYS, workspace_id)
market_source = choose_source("market_source", market_sources, ["manual", "upload"])
with st.expander(t("format")):
    st.download_button(t("template"), MARKET_HEADER, "aba_markets.csv", "text/csv")
    st.code(MARKET_HEADER, language=None)
    st.write(t("how"))
    st.write(t("attest"))

if market_source == "manual":
    with st.expander(tr("Add a price by hand", "Agregar una cuota manualmente")):
        quote_form(workspace_id)
    if "market_optimizer_market_csv" not in st.session_state:
        st.session_state["market_optimizer_market_csv"] = draft.get("market_csv", "")
    market_csv = st.text_area(t("market_csv"), key="market_optimizer_market_csv")
elif market_source == "upload":
    upload = st.file_uploader(t("market_csv"), type=["csv"], key="market_optimizer_upload")
    try:
        if upload is not None and upload.size > MAX_UPLOAD_BYTES:
            raise ValueError
        market_csv = upload.getvalue().decode("utf-8-sig") if upload else ""
    except ValueError:
        invalidate()
        st.error(t("invalid"))
        st.stop()
else:
    market_csv = market_sources[market_source]

with st.expander(t("history")):
    history_sources = session_sources(HISTORY_SOURCE_KEYS, workspace_id)
    history_source = choose_source("history_source", history_sources, ["manual_history"]) if history_sources else "manual_history"
    if history_source == "manual_history":
        history_csv = st.text_area(t("history_csv"), value=draft.get("history_csv", ""), key="market_optimizer_history_csv")
    else:
        history_csv = history_sources[history_source]

# Streamlit discards file upload widgets on navigation. Restore the chosen CSV
# as editable text on return. Removing a file still clears the previous result.
source_key = "manual" if market_source == "upload" else market_source
fingerprint = stable_hash("inputs", [workspace_id, bankroll, source_key, market_csv, history_source, history_csv])
if REPORT_KEY in st.session_state and draft.get("fingerprint") != fingerprint:
    invalidate()
    st.info(t("changed"))
run = st.button(t("run"), key="market_optimizer_run", type="primary")
if run:
    invalidate()
report = st.session_state.get(REPORT_KEY)
if not run and not report:
    st.caption(t("no_report"))
    st.stop()

# Deferred downloads run outside the Streamlit script. Bind the validated
# inputs so an idle tab can re-score them at click time without session access.
try:
    validated_markets = validate_csv(market_csv, workspace_id)
    build = partial(
        build_market_optimizer_preview_from_text, workspace_id, validated_markets,
        validate_csv(history_csv, workspace_id, history=True) if history_csv.strip() else "", bankroll,
    )
    if run:
        report = build()
except (ValueError, ArithmeticError):
    invalidate()
    st.error(t("invalid"))
    st.stop()

if run:
    st.session_state[REPORT_KEY] = report
    st.session_state[SOURCE_KEY] = source_key
    st.session_state["aba_subscriber_workspace"] = workspace_id
    st.session_state[DRAFT_KEY] = {
        "workspace": workspace_id, "bankroll": bankroll, "fingerprint": fingerprint,
        "market_source": source_key, "history_source": history_source,
        "market_csv": market_csv if source_key == "manual" else "",
        "history_csv": history_csv if history_source == "manual_history" else "",
    }

try:
    expiry = price_expiry(report)
    expired = expiry is not None and expiry <= datetime.now(timezone.utc)
except (KeyError, TypeError, ValueError, AttributeError):
    expired = True
if expired:
    invalidate()
    st.warning(t("expired"))
    st.stop()

st.subheader(t("summary"))
st.caption(f"{t('snapshot')} {report['generated_at_utc']}" + (f" · {t('expires')} {expiry.isoformat()}" if expiry else ""))
for column, key in zip(st.columns(4), ("playable_count", "watch_count", "wait_count", "no_play_count")):
    column.metric(t(key), report[key])
st.page_link("pages/subscriber_intelligence.py", label=t("next"))
tables = {"hunter": "market_hunter_rows", "books": "best_book_rows", "avoid": "avoid_list", "chains": "chain_builder_rows"}
for tab, (label, key) in zip(st.tabs([t(name) for name in tables]), tables.items()):
    with tab:
        if label == "chains":
            st.caption(t("chain_note"))
        if report[key]:
            st.dataframe(review_table(report[key]), hide_index=True)
        else:
            st.caption(t("empty"))

def sequence_review(report, source_csv):
    """An explicit flat-stake scenario independent of the simultaneous quote table."""
    from autonomous_betting_agent.chain_analysis import chain_scenario_export
    from autonomous_betting_agent.market_optimizer_preview import PLAYABLE_VALUE
    from autonomous_betting_agent.market_quote import utc_time
    from autonomous_betting_agent.subscriber_report import selection_label

    eligible = [row for row in report["market_hunter_rows"]
                if row["final_action"] == PLAYABLE_VALUE and row.get("chain_eligible")]
    with st.expander(tr("Sequential chain analysis", "Análisis de cadena secuencial")):
        st.caption(tr("Flat one-unit scenarios only. Each step must settle before the next start. A later price needs a new check.",
                      "Escenarios de una unidad fija. Cada paso debe liquidarse antes del siguiente inicio. Vuelve a verificar cada cuota."))
        if len(eligible) < 2:
            st.info(tr("NO BET · At least two verified offers are required.",
                       "SIN APUESTA · Se requieren al menos dos ofertas verificadas."))
            return
        key = "sequence_" + report["optimizer_hash"]
        def label(i):
            r = eligible[i]
            return " · ".join((r["event"], selection_label(r, LANG == "es"), r["sportsbook"], r["event_start_utc"]))
        selected = st.multiselect(tr("Choose two to eight steps", "Elige de dos a ocho pasos"),
                                  list(range(len(eligible))), format_func=label, max_selections=8, key=key)
        if len(selected) < 2:
            return
        ordered = sorted(selected, key=lambda i: utc_time(eligible[i]["event_start_utc"]))
        # The optimizer's single-selection export omits dependency and
        # uncertainty inputs. Recover only these fields by original row hash.
        # Never import a prior decision, confirmation or private free text.
        include = (
            "probability_lower", "probability_upper", "prediction_timestamp",
            "predicted_at_utc", "decision_at_utc", "home_team", "away_team", "expected_settlement_utc",
            "correlation_warning", "same_game_correlation", "lineup_dependency", "weather_dependency",
            "injury_dependency", "market_dependency", "dependency_group",
        )
        selected_ids = {eligible[i]["market_id"] for i in ordered}
        metadata = {}
        for row in parse_csv_text(source_csv):
            identity = stable_hash("market", row, 16)
            if identity in selected_ids:
                metadata[identity] = {field: row[field] for field in include if row.get(field)}
        if metadata.keys() != selected_ids:
            st.warning(t("changed"))
            return
        scenario = []
        for position, i in enumerate(ordered):
            step = {**eligible[i], **metadata[eligible[i]["market_id"]]}
            st.text(label(i))
            if i != ordered[-1]:
                step["expected_settlement_utc"] = st.text_input(
                    tr("Expected settlement (ISO 8601 with offset)", "Liquidación estimada (ISO 8601 con zona horaria)"),
                    key=f"{key}_{i}_end", value=step.get("expected_settlement_utc", ""),
                    placeholder="YYYY-MM-DDThh:mm:ssZ")
            if i != ordered[0]:
                basis = st.text_input(tr("Why assume independence for this scenario? Leave blank if unknown.",
                                         "¿Por qué suponer independencia en este escenario? Si se desconoce, deja en blanco."),
                                      key=f"{key}_{ordered[:position+1]}_basis")
                if basis.strip():
                    step.update(independence_basis=basis, independence_scenario=True)
            scenario.append(step)
        # Freeze only the selected offers. Download callbacks run outside the
        # page and must neither access another workspace nor reuse old math.
        render = partial(chain_scenario_export, tuple(scenario), LANG)
        st.text(render())
        snapshot = stable_hash("sequence", [key, scenario, LANG])
        for column, fmt, mime in zip(st.columns(3), ("txt", "html", "csv"),
                                     ("text/plain", "text/html", "text/csv")):
            with column:
                st.download_button(
                    tr("Chain", "Cadena") + f" · {fmt.upper()}", partial(render, fmt),
                    file_name=f"aba_chain_{LANG}.{fmt}", mime=mime, key=f"{snapshot}_{fmt}", on_click="ignore",
                )


sequence_review(report, validated_markets)

with st.expander(t("safety")):
    st.caption(" ".join(t(key) for key in ("preview_only", "no_files", "no_live")))
    st.json({field: report.get(field) for field in PAGE_CONTRACT_FIELDS}, expanded=False)
    st.write(t("marco"))
    st.json(report["marco_mode"], expanded=False)

st.subheader(t("downloads"))
suffix = f"{workspace_id}_{report['optimizer_hash'].split('_')[-1][:12]}"
exports = (
    ("download_json", "market_optimizer", "json", export_market_optimizer_json),
    ("download_hunter", "market_hunter", "csv", export_market_hunter_csv),
    ("download_books", "best_books", "csv", export_best_books_csv),
    ("download_chains", "chain_builder", "csv", export_chain_builder_csv),
    ("download_avoid", "avoid_list", "csv", export_avoid_list_csv),
    ("download_marco", "marco_mode", "json", export_marco_mode_json),
    ("download_manifest", "market_optimizer_manifest", "json", export_market_optimizer_manifest_json),
)
columns = st.columns(2)
for index, (label, name, ext, export) in enumerate(exports):
    data = (lambda fn=export, builder=build: fn(builder())) if hasattr(st, "App") else export(report)
    with columns[index % 2]:
        st.download_button(
            t(label), data, file_name=f"aba_{name}_{workspace_id}.{ext}",
            mime="application/json" if ext == "json" else "text/csv", key=f"{name}_{ext}_{suffix}", on_click="ignore",
        )
