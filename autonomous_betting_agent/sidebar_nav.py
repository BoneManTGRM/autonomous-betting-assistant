from __future__ import annotations

import base64
import html
from typing import Any

from .ui_theme import APP_THEME_CSS

APP_TAGLINE = 'Powered by Reparodynamics'
APP_TAGLINE_ES = 'Impulsado por Reparodynamics'
GLOBAL_LANGUAGE_KEY = 'aba_global_language'
ADVANCED_NAV_KEY = 'aba_show_advanced_tools'
LANGUAGE_KEYS = [
    'global_language','dashboard_language','signal_board_language','pro_predictor_language','odds_lock_pro_language','fresh_odds_slate_builder_language','market_optimizer_language','market_dashboard_bridge_language','market_workflow_integration_language','pro_recommendation_cards_language','subscriber_intelligence_language','subscriber_ledger_language','subscriber_export_center_language','real_page_wiring_audit_language','proof_hardening_closeout_language','report_studio_language','proof_center_language','public_proof_share_language','client_proof_viewer_language','local_control_center_language','local_calibration_dashboard_language','learning_memory_language','storage_diagnostics_language','reset_storage_language','reparodynamics_language','shadow_mode_results_language',
]
CORE_TOOLS: tuple[tuple[str, str, str], ...] = (
    ('Dashboard', 'Dashboard', 'pages/dashboard.py'),
    ('Pro Predictor', 'Predictor Pro', 'pages/pro_predictor_volume.py'),
    ('Fresh Odds Slate Builder', 'Generador de cuotas recientes', 'pages/fresh_odds_slate_builder.py'),
    ('Odds Lock Pro', 'Odds Lock Pro', 'pages/odds_lock_pro.py'),
    ('Report Studio', 'Report Studio', 'pages/report_studio.py'),
    ('Prediction Reports', 'Reportes de pronósticos', 'pages/prediction_reports.py'),
    ('Proof Center', 'Centro de Prueba', 'pages/proof_center.py'),
)
ADVANCED_TOOLS: tuple[tuple[str, str, str], ...] = (
    ('Ticket Lab', 'Laboratorio de boletos', 'pages/ticket_lab.py'),
    ('Signal Board', 'Panel de Señales', 'pages/signal_board.py'),
    ('Market Optimizer', 'Optimizador de mercados', 'pages/market_optimizer.py'),
    ('Pro Recommendation Cards', 'Fichas de recomendaciones', 'pages/pro_recommendation_cards.py'),
    ('Subscriber Intelligence', 'Análisis por suscriptor', 'pages/subscriber_intelligence.py'),
    ('Subscriber Ledger', 'Historial de suscriptores', 'pages/subscriber_ledger.py'),
    ('Subscriber Export Center', 'Exportar informes', 'pages/subscriber_export_center.py'),
    ('Forecast Accuracy', 'Precisión de pronósticos', 'pages/local_calibration_dashboard.py'),
    ('Market Dashboard Bridge', 'Conexión con el panel de mercados', 'pages/market_dashboard_bridge.py'),
    ('Market Workflow Integration', 'Integración de mercados', 'pages/market_workflow_integration.py'),
    ('Real Page Wiring Audit', 'Auditoría de conexiones', 'pages/real_page_wiring_audit.py'),
    ('Proof Hardening Closeout', 'Verificación final de pruebas', 'pages/proof_hardening_closeout.py'),
    ('Public Proof Share', 'Compartir Prueba Pública', 'pages/public_proof_share.py'),
    ('Client Proof Viewer', 'Visor de Prueba para Cliente', 'pages/client_proof_viewer.py'),
    ('Local Control Center', 'Centro de Control Local', 'pages/local_control_center.py'),
    ('Forward Test Tracker', 'Seguimiento prospectivo', 'pages/forward_test_tracker.py'),
    ('Learning Memory', 'Memoria de Aprendizaje', 'pages/learn_memory_safe.py'),
    ('Storage Diagnostics', 'Diagnóstico de Almacenamiento', 'pages/storage_diagnostics.py'),
    ('Reset Storage', 'Reiniciar almacenamiento', 'pages/reset_storage.py'),
)
TOOLS: tuple[tuple[str, str, str], ...] = CORE_TOOLS + ADVANCED_TOOLS
REPARODYNAMICS_PAGE = ('Reparodynamics', 'Reparodynamics', 'pages/reparodynamics.py')
PRO_PREDICTOR_LARGE_LIST_70_DEFAULTS = {'baseline_accuracy_min_books': 1,'baseline_accuracy_min_model_prob': 0.58,'baseline_accuracy_min_edge': -0.03,'baseline_accuracy_strong_edge': 0.04,'baseline_accuracy_min_strength': 38.0,'baseline_accuracy_use_high_conf': True,'baseline_accuracy_max_high_conf': 700,'baseline_accuracy_min_high_prob': 0.58,'baseline_accuracy_min_high_edge': -0.03,'baseline_accuracy_min_high_strength': 38.0,'baseline_accuracy_min_high_agent': 35.0}
SIDEBAR_CSS = '''<style>
section[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top: 0; }
section[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] { min-height: 44px; height: auto; padding: .42rem .82rem; border-radius: 7px; margin: .18rem 0; text-decoration: none !important; font-weight: 650; white-space: normal; }
section[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p { white-space: normal; overflow-wrap: anywhere; }
section[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]:hover { background: rgba(185,239,201,.12); }
section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h3 { margin-top: .65rem; }
.aba-sidebar-brand { background: #102018; background: linear-gradient(155deg, #142c23, #102018); border: 1px solid #557b6e; border-radius: 12px; padding: .7rem; margin-bottom: .75rem; }
.aba-sidebar-title { color: #eef7f4; font-size: 1.45rem; line-height: 1.2; font-weight: 800; margin: .1rem 0 .3rem 0; }
.aba-sidebar-tagline { color: #bad1c6; font-size: .85rem; line-height: 1.5; }
.aba-sidebar-section { color: #bad1c6; background: #102018; border-radius: 7px; padding: .3rem .5rem; font-size: .78rem; font-weight: 800; letter-spacing: .08rem; text-transform: uppercase; margin: .85rem 0 .25rem 0; }
.aba-safe-download { display:inline-block; padding:.65rem 1rem; border-radius:7px; background:#b9efc9; color:#082017!important; text-decoration:none!important; font-weight:650; margin:.35rem 0; }
</style>
'''
GLOBAL_UPLOAD_ES_CSS = '''<style>
/* Streamlit renders separate buttons for adding and removing selected files.
   Translate only the initial upload button. Keep the native + and × icons. */
div[data-testid="stFileUploader"] button[data-testid="stBaseButton-secondary"],
div[data-testid="stFileUploader"] button[data-testid="stBaseButton-secondary"] * {
  font-size: 0 !important; line-height: 0 !important;
}
div[data-testid="stFileUploader"] button[data-testid="stBaseButton-secondary"]::after {
  content: "Subir"; font-size: 1rem !important; line-height: 1.2 !important; white-space: nowrap !important;
}
body div[data-testid="stFileUploader"] button *::after,
body div[data-testid="stFileUploader"] [data-testid="stFileChipDeleteBtn"]::after {
  content: none !important; display: none !important;
}
div[data-testid="stFileUploaderDropzoneInstructions"] span { font-size: 0 !important; }
div[data-testid="stFileUploaderDropzoneInstructions"] span::after {
  content: "Archivo compatible"; font-size: .9rem !important;
}
[class*="st-key-aba_prospective_v1_soccer_v1_"] div[data-testid="stFileUploaderDropzoneInstructions"] span::after {
  content: "Hasta 2 MB por archivo";
}
</style>
'''


def normalize_language(value: Any) -> str:
    text = str(value or '').strip().lower()
    if text.startswith('es') or 'español' in text or 'espanol' in text:
        return 'es'
    return 'en'


def _language_label(value: Any) -> str:
    return 'Español' if normalize_language(value) == 'es' else 'English'


def _current_language(st: Any) -> str:
    value = st.session_state.get(GLOBAL_LANGUAGE_KEY)
    if value in ('English', 'Español'):
        return value
    for key in LANGUAGE_KEYS:
        value = st.session_state.get(key)
        if value in ('English', 'Español'):
            return value
    return 'English'


def _sync_global_from_radio(widget_key: str) -> None:
    import streamlit as st
    language = _language_label(st.session_state.get(widget_key, st.session_state.get(GLOBAL_LANGUAGE_KEY, 'English')))
    st.session_state[GLOBAL_LANGUAGE_KEY] = language


def _label(item: tuple[str, str, str], language: str) -> str:
    return item[1] if normalize_language(language) == 'es' else item[0]


def _render_page_link(st: Any, item: tuple[str, str, str], language: str, current_page: str) -> None:
    label = _label(item, language)
    path = item[2]
    safe_label = html.escape(label)
    if current_page == path.split('/')[-1].removesuffix('.py') or (current_page == 'pro_predictor' and path == 'pages/pro_predictor_volume.py'):
        st.markdown(f'**● {safe_label}**')
    else:
        st.page_link(path, label=label)


def _sidebar_language_option(option: str, language: str) -> str:
    if normalize_language(language) == 'es' and option == 'English':
        return 'Inglés'
    return option


def _sidebar_language_label(language: str) -> str:
    return 'Idioma' if normalize_language(language) == 'es' else 'Language'


def _advanced_toggle_label(language: str) -> str:
    return 'Mostrar herramientas avanzadas' if normalize_language(language) == 'es' else 'Show advanced tools'


def _section_label(text_en: str, text_es: str, language: str) -> str:
    return text_es if normalize_language(language) == 'es' else text_en


def _bdl_ready() -> bool:
    # Streamlit Cloud can load the sidebar before the optional runtime bridge.
    from .deployment_health_tools import balldontlie_key_status
    return balldontlie_key_status() == 'configured'


def _bdl_status(language: str, configured: bool) -> str:
    """Describe key presence, not untested provider availability or access."""
    if normalize_language(language) == 'es':
        if configured:
            return 'BallDontLie (BDL): clave configurada; la conexión y el acceso a datos no se han comprobado.'
        return 'BallDontLie (BDL): clave no configurada. Puedes usar datos guardados, archivos CSV y entradas manuales.'
    if configured:
        return 'BallDontLie (BDL): key configured; connection and data access have not been checked.'
    return 'BallDontLie (BDL): key not configured. You can still use saved data and manual/CSV workflows.'


def render_app_sidebar(current_page: str, *, language_key: str = 'global_language', selector: str = 'radio') -> str:
    import streamlit as st
    st.markdown(APP_THEME_CSS, unsafe_allow_html=True)
    language = _language_label(_current_language(st))
    widget_key = f'aba_radio_{language_key}'
    if widget_key not in st.session_state:
        st.session_state[widget_key] = language
    if normalize_language(language) == 'es':
        st.markdown(GLOBAL_UPLOAD_ES_CSS, unsafe_allow_html=True)
    with st.sidebar:
        st.markdown(SIDEBAR_CSS, unsafe_allow_html=True)
        tagline = APP_TAGLINE if language == 'English' else APP_TAGLINE_ES
        st.markdown(f'<div class="aba-sidebar-brand"><div class="aba-sidebar-title">ABA Signal Pro</div><div class="aba-sidebar-tagline">{html.escape(tagline)}</div></div>', unsafe_allow_html=True)
        language = st.radio(
            _sidebar_language_label(language),
            ['English', 'Español'],
            key=widget_key,
            horizontal=True,
            format_func=lambda option: _sidebar_language_option(option, language),
            on_change=_sync_global_from_radio,
            args=(widget_key,),
        )
        st.session_state[GLOBAL_LANGUAGE_KEY] = language
        if normalize_language(language) == 'es':
            st.markdown(GLOBAL_UPLOAD_ES_CSS, unsafe_allow_html=True)
        if current_page != 'home':
            # Native navigation preserves unsaved session data across the six app entrypoints.
            from pathlib import Path
            from streamlit.runtime.scriptrunner import get_script_run_ctx
            context = get_script_run_ctx()
            if context and Path(context.main_script_path).parent.name != 'pages':
                st.page_link(Path(context.main_script_path).name, label='Home' if language == 'English' else 'Inicio')
        st.markdown(f'<div class="aba-sidebar-section">{html.escape(_section_label("Core", "Principal", language))}</div>', unsafe_allow_html=True)
        for item in CORE_TOOLS:
            _render_page_link(st, item, language, current_page)
        show_advanced = bool(st.checkbox(_advanced_toggle_label(language), value=bool(st.session_state.get(ADVANCED_NAV_KEY, False)), key=ADVANCED_NAV_KEY))
        if show_advanced:
            st.markdown(f'<div class="aba-sidebar-section">{html.escape(_section_label("Advanced / Admin", "Avanzado / Admin", language))}</div>', unsafe_allow_html=True)
            for item in ADVANCED_TOOLS:
                _render_page_link(st, item, language, current_page)
            _render_page_link(st, REPARODYNAMICS_PAGE, language, current_page)
        st.caption(_bdl_status(language, _bdl_ready()))
        from .build_info import build_id
        st.caption(("Versión · " if normalize_language(language) == "es" else "Build · ") + build_id())
    return normalize_language(language)


def safe_csv_download(label: str, csv_text: str, filename: str) -> str:
    payload = base64.b64encode(str(csv_text or '').encode('utf-8')).decode('ascii')
    return f'<a class="aba-safe-download" download="{html.escape(filename)}" href="data:text/csv;base64,{payload}">{html.escape(label)}</a>'
