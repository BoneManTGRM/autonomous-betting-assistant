from __future__ import annotations

import base64
import html
import json
import os
from typing import Any

import pandas as pd
import streamlit as st

from autonomous_betting_agent.aba_odds_view import render_odds_desk
from autonomous_betting_agent.commercial_platform_tools import normalize_workspace_id, session_rows, workspace_rows
from autonomous_betting_agent.fresh_odds_slate_builder import (
    build_slate_rows_from_payload,
    fetch_the_odds_api_payload,
    normalize_the_odds_api_events,
    slate_builder_report_section,
    slate_builder_summary,
)
from autonomous_betting_agent.odds_api import is_research_projection
from autonomous_betting_agent.pick_hold_store import save_held_rows
from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.ui_i18n import localize_dataframe

st.set_page_config(page_title="Fresh Odds Slate Builder", layout="wide")
LANG = render_app_sidebar("fresh_odds_slate_builder", language_key="fresh_odds_slate_builder_language", selector="radio")

SPORT_PRESETS = {
    "NBA": {"sport_key": "basketball_nba", "regions": "us", "markets": "h2h,spreads,totals"},
    "WNBA": {"sport_key": "basketball_wnba", "regions": "us", "markets": "h2h,spreads,totals"},
    "MLB": {"sport_key": "baseball_mlb", "regions": "us", "markets": "h2h,spreads,totals"},
    "NFL": {"sport_key": "americanfootball_nfl", "regions": "us", "markets": "h2h,spreads,totals"},
    "NHL": {"sport_key": "icehockey_nhl", "regions": "us", "markets": "h2h,spreads,totals"},
    "EPL Soccer": {"sport_key": "soccer_epl", "regions": "us,uk,eu", "markets": "h2h,spreads,totals"},
}
MARKET_LABELS = {"Moneyline / winner": "h2h", "Spread / handicap": "spreads", "Game total": "totals"}

TEXT = {
    "en": {
        "title": "Fresh Odds Slate Builder",
        "caption": "Build a fresh sportsbook slate and send ready rows forward.",
        "quick_start": "Open ABA Odds to compare prices for free. You can also import a Pro Predictor CSV or enable a provider below.",
        "fetch": "Fresh odds fetch",
        "sport_preset": "Sport",
        "bet_types": "Bet types to include",
        "fetch_button": "Fetch odds for selected sport",
        "missing_key": "ODDS_API_KEY or THE_ODDS_API_KEY is not configured in Streamlit secrets.",
        "advanced_fetch": "Advanced API settings — usually leave closed",
        "sport_key": "Custom The Odds API sport key",
        "regions": "Regions",
        "markets": "Raw markets string",
        "bookmakers": "Bookmaker filter — optional",
        "csv_import": "Import Pro Predictor CSV",
        "csv_upload": "Upload Pro Predictor CSV",
        "csv_loaded": "CSV rows loaded and sent forward.",
        "manual": "Advanced: import raw API JSON — usually skip",
        "upload": "Upload JSON from an API response",
        "api_name": "API payload type",
        "summary": "Slate summary",
        "rows": "All generated rows",
        "ready": "Ready rows to send forward",
        "missing": "Rows needing review",
        "report": "Technical report — optional",
        "send": "Send ready rows forward",
        "sent": "Ready rows were copied to the next-step session.",
        "download": "Download slate CSV",
        "empty_rows": "No rows yet. Fetch odds, upload CSV, or import JSON first.",
    },
    "es": {
        "title": "Generador de cuotas recientes",
        "caption": "Compara momios y envía las selecciones que estén listas.",
        "quick_start": "Abre ABA Odds para comparar momios gratis. También puedes importar un CSV de Predictor Pro o activar un proveedor más abajo.",
        "fetch": "Consultar momios actuales",
        "sport_preset": "Deporte",
        "bet_types": "Tipos de apuesta a incluir",
        "fetch_button": "Consultar momios del deporte seleccionado",
        "missing_key": "ODDS_API_KEY o THE_ODDS_API_KEY no está configurada en Streamlit secrets.",
        "advanced_fetch": "Configuración avanzada de la API",
        "sport_key": "Clave personalizada The Odds API",
        "regions": "Regiones",
        "markets": "Códigos de mercados",
        "bookmakers": "Filtro por casa de apuestas (opcional)",
        "csv_import": "Importar CSV de Predictor Pro",
        "csv_upload": "Subir CSV de Predictor Pro",
        "csv_loaded": "Filas CSV cargadas y enviadas.",
        "manual": "Importar respuesta original en JSON (avanzado)",
        "upload": "Subir JSON de una respuesta API",
        "api_name": "Proveedor de la respuesta",
        "summary": "Resumen de selecciones",
        "rows": "Todas las filas generadas",
        "ready": "Filas listas para enviar",
        "missing": "Filas para revisar",
        "report": "Reporte técnico (opcional)",
        "send": "Enviar filas listas",
        "sent": "Se copiaron las selecciones listas al siguiente paso.",
        "download": "Descargar selecciones en CSV",
        "empty_rows": "Aún no hay selecciones. Consulta momios o importa un archivo CSV o JSON.",
    },
}


def t(key: str) -> str:
    return TEXT.get(LANG, TEXT["en"]).get(key, TEXT["en"].get(key, key))


def display_frame(frame: pd.DataFrame) -> pd.DataFrame:
    return localize_dataframe(frame, LANG)


def csv_link(label: str, frame: pd.DataFrame, filename: str) -> None:
    data = base64.b64encode(frame.to_csv(index=False).encode("utf-8")).decode("ascii")
    st.markdown(f'<a href="data:text/csv;base64,{data}" download="{html.escape(filename)}" style="display:block;text-align:center;background:#ef5350;color:white;padding:.75rem 1rem;border-radius:.45rem;text-decoration:none;font-weight:700;">{html.escape(label)}</a>', unsafe_allow_html=True)


def show_table(title: str, frame: pd.DataFrame) -> None:
    st.subheader(title)
    if frame.empty:
        st.caption("Sin filas en esta categoría." if LANG == "es" else "No rows in this category.")
    else:
        st.dataframe(display_frame(frame), width="stretch", hide_index=True)


def get_secret(*names: str) -> str:
    for name in names:
        try:
            value = str(st.secrets.get(name, "") or "").strip()
            if value:
                return value
        except Exception:
            pass
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def _load_json_upload(upload: Any) -> Any:
    return None if upload is None else json.loads(upload.read().decode("utf-8"))


def _selected_markets(labels: list[str]) -> str:
    values = [MARKET_LABELS[label] for label in labels if label in MARKET_LABELS]
    return ",".join(values) or "h2h"


def _current_fetch_settings() -> tuple[str, str, str, str]:
    preset = st.session_state.get("fosb_sport_preset") or "NBA"
    defaults = SPORT_PRESETS.get(str(preset), SPORT_PRESETS["NBA"])
    return (
        str(st.session_state.get("fosb_custom_sport_key") or defaults["sport_key"]).strip(),
        str(st.session_state.get("fosb_regions") or defaults["regions"]).strip(),
        str(st.session_state.get("fosb_markets") or defaults["markets"]).strip(),
        str(st.session_state.get("fosb_bookmakers") or "").strip(),
    )


def _ready_csv_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    out = frame.copy().fillna("")
    if "decimal_odds" not in out.columns and "decimal_price" in out.columns:
        out["decimal_odds"] = out["decimal_price"]
    if "decimal_price" not in out.columns and "decimal_odds" in out.columns:
        out["decimal_price"] = out["decimal_odds"]
    if "market" not in out.columns and "market_type" in out.columns:
        out["market"] = out["market_type"]
    if "market_type" not in out.columns and "market" in out.columns:
        out["market_type"] = out["market"]
    if "selection" not in out.columns and "prediction" in out.columns:
        out["selection"] = out["prediction"]
    if "prediction" not in out.columns and "selection" in out.columns:
        out["prediction"] = out["selection"]
    if "bookmaker" not in out.columns:
        out["bookmaker"] = out.get("sportsbook", "imported_csv")
    out["slate_builder_source"] = "pro_predictor_csv_import"
    out["slate_builder_generated_at"] = pd.Timestamp.utcnow().isoformat()
    out["slate_builder_api_name"] = out.get("odds_source", "Pro Predictor CSV")
    out["slate_builder_ready_for_advisory_pipeline"] = True
    out["slate_builder_missing_fields"] = ""
    out["slate_builder_price_available"] = True
    return out.to_dict("records")


def scoped_slate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    scoped = workspace_rows(rows, workspace)
    if len(scoped) != len(rows):
        st.error("El archivo pertenece a otro espacio." if LANG == "es" else "File belongs to another workspace.")
        st.stop()
    return scoped.assign(test_window_id=workspace).to_dict("records")


def send_forward(rows: list[dict[str, Any]]) -> None:
    rows = scoped_slate(rows)
    # New odds are candidates, never a refreshed proof ledger.
    for key in ("fresh_odds_slate_builder_rows", "pro_predictor_latest_rows", "pro_predictor_high_confidence_rows",
                "odds_lock_pro_candidate_rows", "ara_latest_predictions"):
        st.session_state[key] = rows
        save_held_rows(key, rows, workspace)
    st.session_state["ara_latest_predictions_source"] = "Fresh Odds Slate Builder"


workspace = normalize_workspace_id(st.session_state.get("aba_test_window_id") or "test_01")
st.title(t("title"))
st.caption(t("caption"))
st.info(t("quick_start"))
render_odds_desk(LANG)
rows: list[dict[str, Any]] = []

st.subheader(t("fetch"))
selected_sport = st.selectbox(t("sport_preset"), list(SPORT_PRESETS), index=0, key="fosb_sport_preset",
                              format_func=lambda s: "Fútbol de Inglaterra (EPL)" if LANG == "es" and s == "EPL Soccer" else s)
market_names_es = {"h2h": "Ganador", "spreads": "Hándicap", "totals": "Total del partido"}
selected_markets = st.multiselect(
    t("bet_types"), list(MARKET_LABELS), default=list(MARKET_LABELS), key="fosb_market_labels",
    format_func=lambda label: market_names_es[MARKET_LABELS[label]] if LANG == "es" else label,
)
defaults = SPORT_PRESETS.get(selected_sport, SPORT_PRESETS["NBA"])
if st.session_state.get("fosb_last_preset") != selected_sport:
    st.session_state["fosb_custom_sport_key"] = defaults["sport_key"]
    st.session_state["fosb_regions"] = defaults["regions"]
    st.session_state["fosb_last_preset"] = selected_sport
if st.session_state.get("fosb_last_markets") != selected_markets:
    st.session_state["fosb_markets"] = _selected_markets(selected_markets)
    st.session_state["fosb_last_markets"] = selected_markets

with st.expander(t("advanced_fetch"), expanded=False):
    st.text_input(t("sport_key"), key="fosb_custom_sport_key")
    st.text_input(t("regions"), key="fosb_regions")
    st.text_input(t("markets"), key="fosb_markets")
    st.text_input(t("bookmakers"), value="", key="fosb_bookmakers")

allow_provider = st.toggle(
    "Activar consultas a The Odds API en esta página (pueden consumir créditos)" if LANG == "es"
    else "Enable The Odds API on this page (requests may use credits)",
    value=False, key=f"fosb_provider_opt_in_{workspace}",
)
if st.button(t("fetch_button"), type="primary", disabled=not allow_provider) and allow_provider:
    sport_key, regions, markets, bookmakers = _current_fetch_settings()
    api_key = get_secret("ODDS_API_KEY", "THE_ODDS_API_KEY")
    if not api_key:
        st.warning(t("missing_key"))
    else:
        try:
            payload = fetch_the_odds_api_payload(api_key, sport_key=sport_key, regions=regions, markets=markets, bookmakers=bookmakers)
            rows = []
            for market in [item.strip() for item in markets.split(",") if item.strip()]:
                rows.extend(normalize_the_odds_api_events(payload, sport=sport_key, market=market, bookmaker_filter=bookmakers))
            st.session_state["fresh_odds_slate_builder_rows"] = scoped_slate(rows)
            if rows:
                st.success(f"Se obtuvieron {len(rows)} filas." if LANG == "es" else f"Fetched {len(rows)} rows.")
            else:
                st.warning("El proveedor no devolvió momios utilizables." if LANG == "es"
                           else "The provider returned no usable odds for these settings.")
        except Exception:
            st.error("No se pudieron consultar los momios." if LANG == "es" else "Could not fetch odds. Check provider settings.")

with st.expander(t("csv_import"), expanded=True):
    csv_upload = st.file_uploader(t("csv_upload"), type=["csv"], key=f"fosb_predictor_csv_upload_{workspace}")
    if csv_upload is not None:
        try:
            imported = pd.read_csv(csv_upload)
            if ("odds_source" in imported
                    and imported["odds_source"].astype(str).str.startswith("aba_odds_v1_").any()):
                st.warning("Abre este CSV de investigación en el Optimizador de mercados." if LANG == "es"
                           else "Open this research CSV in Market Optimizer. It contains no predictions.")
            else:
                rows = _ready_csv_rows(imported)
                send_forward(rows)
                st.success(f"{t('csv_loaded')} ({len(rows)})")
        except Exception:
            st.error("No se pudo importar el CSV." if LANG == "es" else "Could not import CSV.")

with st.expander(t("manual"), expanded=False):
    st.caption("Usa esta opción si ya tienes la respuesta original de una API." if LANG == "es"
               else "Use this only when another tool already gave you a raw API response file.")
    api_name = st.selectbox(t("api_name"), ["The Odds API", "SportsDataIO"], index=0)
    upload = st.file_uploader(t("upload"), type=["json"], key=f"fosb_upload_{workspace}")

if upload is not None:
    # A rejected upload must not leave a previous slate available to send.
    st.session_state.pop("fresh_odds_slate_builder_rows", None)
    try:
        payload = _load_json_upload(upload)
        if is_research_projection(payload):
            st.warning("Este archivo es solo para investigación. Sube el JSON original del proveedor."
                       if LANG == "es" else
                       "This file is for research only. Upload the original provider JSON.")
            st.stop()
        rows = build_slate_rows_from_payload(api_name, payload, sport="", market="")
        st.session_state["fresh_odds_slate_builder_rows"] = scoped_slate(rows)
    except Exception:
        st.error("No se pudo importar el JSON." if LANG == "es" else "Could not import JSON.")
        st.stop()

rows = rows or session_rows(st.session_state, "fresh_odds_slate_builder_rows", workspace).to_dict("records")
frame = pd.DataFrame(rows)
if frame.empty:
    st.subheader(t("summary"))
    st.info(t("empty_rows"))
    st.stop()

summary = slate_builder_summary(rows)
show_table(t("summary"), summary)
show_table(t("rows"), frame)
ready_frame = frame[frame.get("slate_builder_ready_for_advisory_pipeline", pd.Series(dtype=bool)).fillna(False).astype(bool)].copy()
missing_frame = frame[frame.get("slate_builder_missing_fields", pd.Series(dtype=str)).fillna("").astype(str) != ""].copy()
show_table(t("ready"), ready_frame)
show_table(t("missing"), missing_frame)

if not ready_frame.empty:
    if st.button(t("send"), type="primary"):
        send_forward(ready_frame.to_dict("records"))
        st.success(t("sent"))
    csv_link(t("download"), frame, "fresh_odds_slate_builder.csv")

with st.expander(t("report"), expanded=False):
    st.text_area(t("report"), value=slate_builder_report_section(rows), height=260)
