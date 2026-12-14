from __future__ import annotations

import base64
import html
from typing import Any, Mapping

import pandas as pd
import streamlit as st

import autonomous_betting_agent.advisory_i18n_phase3e5  # noqa: F401
import autonomous_betting_agent.ui_i18n_phase3e  # noqa: F401
from autonomous_betting_agent.advisory_odds_value_display import (
    ADVISORY_WARNING,
    SAFETY_CONFIRMATION,
    advisory_csv_frame,
    advisory_frame,
    advisory_report_text,
    advisory_summary_counts,
    blocked_reason_summary,
    duplicate_conflict_summary,
    fresh_slate_readiness_check,
    line_shopping_summary,
    playable_table,
    prediction_only_table,
    sportsbook_hold_summary,
    stale_line_summary,
    validate_advisory_rows,
    watchlist_table,
)
from autonomous_betting_agent.commercial_platform_tools import (
    filter_locked_proof_rows,
    load_persistent_ledger,
    merge_ledgers,
    normalize_workspace_id,
    proof_audit_summary,
    save_persistent_ledger,
    select_workspace,
    session_rows,
    workspace_rows,
)
from autonomous_betting_agent.dynamic_odds_display import build_dynamic_odds_shadow_rows, dynamic_odds_shadow_safety_summary
from autonomous_betting_agent.four_tool_orchestrator import page_health_frame
from autonomous_betting_agent.odds_lock_tools import (
    client_view,
    daily_report,
    lock_rows,
    lock_status,
    now_utc,
    parse_datetime_utc,
    performance_by_group,
    prepare_lock_candidates,
    profit_units,
    proof_hash,
    proof_id_from_hash,
    summarize_locked_picks,
)
from autonomous_betting_agent.odds_math_control_panel import render_dynamic_odds_control_panel
from autonomous_betting_agent.pick_hold_store import load_first_available, save_held_rows
from autonomous_betting_agent.row_normalizer import normalize_frame, safe_text
from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.storage import LocalStorage
from autonomous_betting_agent.ui_i18n import localize_dataframe, localize_value

st.set_page_config(page_title='Odds Lock Pro', layout='wide')
LANG = render_app_sidebar('odds_lock_pro', language_key='odds_lock_pro_language', selector='radio')

TEXT = {
    'en': {
        'title': 'Odds Lock Pro',
        'caption': 'Create timestamped research/test locks and persistent proof ledgers.',
        'info': 'Use this page to lock rows before games start. Public Proof Dashboard reads the saved proof ledger.',
        'test_window': 'Test Window ID',
        'test_window_help': 'Use the same ID in Public Proof Dashboard, such as test_01.',
        'input': 'Input',
        'use_session': 'Use latest saved/session rows',
        'upload': 'Upload prediction or locked-ledger CSV',
        'source': 'Input source',
        'include_watch': 'Include watch/tracker rows',
        'analyst': 'Analyst / brand name',
        'max_units': 'Max stake units per pick',
        'daily_exposure_limit': 'Daily exposure limit',
        'per_sport_exposure_limit': 'Per-sport exposure limit',
        'shortlist': 'Highest-confidence shortlist',
        'use_shortlist': 'Use shortlist',
        'max_shortlist': 'Max shortlist rows',
        'min_shortlist_prob': 'Minimum model probability',
        'min_shortlist_score': 'Minimum agent score',
        'lock_research': 'Create research/test future-only ledger',
        'lock': 'Create official +EV future-only ledger',
        'research_lock_created': 'Created and saved research/test locked rows',
        'lock_created': 'Created and saved official +EV locked rows',
        'research_lock_not_created': 'No research/test ledger was created.',
        'lock_not_created': 'No official +EV ledger was created.',
        'no_rows': 'No rows found. Run Pro Predictor first or upload a CSV.',
        'no_locked': 'No locked proof rows yet.',
        'locked': 'Locked proof ledger',
        'research_candidates_tab': 'Research/Test candidates',
        'official_candidates_tab': 'Official +EV candidates',
        'dashboard': 'Proof dashboard',
        'reports': 'Report generator',
        'exposure': 'Exposure',
        'client': 'Client view',
        'advisory_odds_value': 'Advisory Odds Value',
        'input_rows': 'Input rows',
        'persistent_rows': 'Saved ledger',
        'reviewed': 'Reviewed',
        'research_candidates': 'Research/Test',
        'official_candidates': 'Official +EV',
        'uploaded_locked': 'Uploaded locked',
        'rows': 'Rows',
        'resolved': 'Resolved',
        'record': 'Record',
        'hit_rate': 'Hit rate',
        'units': 'Units',
        'roi': 'ROI',
        'valid': 'Valid pre-start locks',
        'proof_quality': 'Proof quality',
        'download_locked': 'Download locked proof CSV',
        'download_client': 'Download client-view CSV',
        'download_advisory_csv': 'Download advisory odds CSV',
        'save_persistent': 'Re-save locked rows to this test ledger',
        'saved_persistent': 'Saved to persistent test ledger',
        'blocker_summary': 'Why rows were blocked',
        'blocked_preview': 'Blocked-row diagnostic preview',
        'no_research_candidates': 'No research/test candidates found.',
        'no_official_candidates': 'No official +EV candidates found. Research/test may still be usable.',
        'no_review_rows': 'No rows reached lock-candidate review.',
        'report_language': 'Report language',
        'public_only': 'Public/client-safe view',
        'report': 'Copy/paste report',
        'advisory_report': 'Copy/paste advisory report',
        'handoff': 'Handoff health',
        'saved_note': 'This version loads Pro Predictor handoff rows from session, local memory, and local JSON fallback.',
        'none': 'none',
        'active_test_ledger': 'Active test ledger',
        'persistent_ledger': 'persistent ledger',
        'local_sqlite_updated': 'Local SQLite proof store updated',
        'local_csv_updated': 'Local CSV fallback proof store updated',
        'local_storage_save_skipped': 'Local storage save skipped',
        'saved_rows': 'saved',
        'research_test_source': 'research/test',
        'official_ev_source': 'official +EV',
        'by_sport': 'By sport',
        'by_market': 'By market',
        'dynamic_odds_shadow': 'Dynamic Odds Shadow Math',
        'dynamic_odds_warning': 'Dynamic Odds is Shadow Mode only. These values do not change live picks, lock readiness, EV, stake, bankroll, grading, proof ledgers, or model probability.',
        'dynamic_odds_empty': 'No rows available for Dynamic Odds Shadow display.',
        'advisory_prediction_only_note': 'These may be good predictions, but the current price does not show playable positive EV.',
        'advisory_empty': 'No rows available for Advisory Odds Value display.',
        'advisory_safety_banner': 'Advisory safety banner',
        'advisory_summary': 'Advisory summary',
        'playable_advisory': 'Playable +EV advisory table',
        'watchlist_advisory': 'Watchlist-value table',
        'prediction_only_advisory': 'Prediction-only table',
        'blocked_advisory': 'Blocked rows by reason',
        'hold_advisory': 'Sportsbook hold table',
        'line_shopping_advisory': 'Best-price line-shopping table',
        'stale_advisory': 'Stale-line warning table',
        'conflict_advisory': 'Duplicate/conflict table',
        'validation_advisory': 'Proof-safety validation',
        'fresh_slate_readiness': 'Fresh Slate Readiness',
        'fresh_slate_readiness_details': 'Fresh slate readiness details',
        'readiness_score': 'Readiness score',
        'readiness_status': 'Readiness status',
    },
    'es': {
        'title': 'Odds Lock Pro',
        'caption': 'Crea bloqueos investigacion/prueba y ledgers persistentes.',
        'info': 'Usa esta pagina para bloquear filas antes de los juegos. El Dashboard Publico lee el ledger guardado.',
        'test_window': 'ID de ventana de prueba',
        'test_window_help': 'Usa el mismo ID en el Dashboard Publico, como test_01.',
        'input': 'Entrada',
        'use_session': 'Usar ultimas filas guardadas/sesion',
        'upload': 'Subir CSV de predicciones o ledger bloqueado',
        'source': 'Fuente de entrada',
        'include_watch': 'Incluir filas watch/tracker',
        'analyst': 'Analista / marca',
        'max_units': 'Maximo de unidades por pick',
        'daily_exposure_limit': 'Limite diario de exposicion',
        'per_sport_exposure_limit': 'Limite de exposicion por deporte',
        'shortlist': 'Lista corta de maxima confianza',
        'use_shortlist': 'Usar lista corta',
        'max_shortlist': 'Maximo de filas',
        'min_shortlist_prob': 'Probabilidad minima',
        'min_shortlist_score': 'Puntaje minimo',
        'lock_research': 'Crear ledger investigacion/prueba futuro',
        'lock': 'Crear ledger oficial +EV futuro',
        'research_lock_created': 'Filas investigacion/prueba creadas y guardadas',
        'lock_created': 'Filas oficiales +EV creadas y guardadas',
        'research_lock_not_created': 'No se creo ledger investigacion/prueba.',
        'lock_not_created': 'No se creo ledger oficial +EV.',
        'no_rows': 'No hay filas. Ejecuta Predictor Pro o sube un CSV.',
        'no_locked': 'Aun no hay filas bloqueadas.',
        'locked': 'Ledger bloqueado',
        'research_candidates_tab': 'Candidatos investigacion/prueba',
        'official_candidates_tab': 'Candidatos oficiales +EV',
        'dashboard': 'Dashboard de prueba',
        'reports': 'Generador de reportes',
        'exposure': 'Exposicion',
        'client': 'Vista cliente',
        'advisory_odds_value': 'Valor de Odds Asesoría',
        'input_rows': 'Filas entrada',
        'persistent_rows': 'Ledger guardado',
        'reviewed': 'Revisadas',
        'research_candidates': 'Investigacion/prueba',
        'official_candidates': 'Oficial +EV',
        'uploaded_locked': 'Bloqueos subidos',
        'rows': 'Filas',
        'resolved': 'Resueltas',
        'record': 'Record',
        'hit_rate': 'Acierto',
        'units': 'Unidades',
        'roi': 'ROI',
        'valid': 'Bloqueos validos antes del inicio',
        'proof_quality': 'Calidad prueba',
        'download_locked': 'Descargar CSV bloqueado',
        'download_client': 'Descargar CSV cliente',
        'download_advisory_csv': 'Descargar CSV asesoría',
        'save_persistent': 'Re-guardar filas bloqueadas',
        'saved_persistent': 'Guardado en ledger persistente',
        'blocker_summary': 'Por que se bloquearon',
        'blocked_preview': 'Diagnostico de filas bloqueadas',
        'no_research_candidates': 'No hay candidatos investigacion/prueba.',
        'no_official_candidates': 'No hay candidatos +EV. Investigacion/prueba aun puede servir.',
        'no_review_rows': 'Ninguna fila llego a revision.',
        'report_language': 'Idioma del reporte',
        'public_only': 'Vista segura publico/cliente',
        'report': 'Reporte para copiar/pegar',
        'advisory_report': 'Reporte asesoría para copiar/pegar',
        'handoff': 'Salud del traspaso',
        'saved_note': 'Esta version carga filas de Predictor Pro desde sesion, memoria local y JSON local.',
        'none': 'ninguna',
        'active_test_ledger': 'Ledger de prueba activo',
        'persistent_ledger': 'ledger persistente',
        'local_sqlite_updated': 'Almacen SQLite local de prueba actualizado',
        'local_csv_updated': 'Respaldo CSV local de prueba actualizado',
        'local_storage_save_skipped': 'Guardado local omitido',
        'saved_rows': 'guardadas',
        'research_test_source': 'investigacion/prueba',
        'official_ev_source': 'oficial +EV',
        'by_sport': 'Por deporte',
        'by_market': 'Por mercado',
        'dynamic_odds_shadow': 'Matematica Shadow de Dynamic Odds',
        'dynamic_odds_warning': 'Dynamic Odds es solo Shadow Mode. Estos valores no cambian picks en vivo, preparacion de bloqueo, EV, stake, bankroll, calificacion, ledgers de prueba ni probabilidad del modelo.',
        'dynamic_odds_empty': 'No hay filas disponibles para mostrar Dynamic Odds Shadow.',
        'advisory_prediction_only_note': 'Pueden ser buenas predicciones, pero el precio actual no muestra EV positivo jugable.',
        'advisory_empty': 'No hay filas disponibles para Valor de Odds Asesoría.',
        'advisory_safety_banner': 'Banner de seguridad asesoría',
        'advisory_summary': 'Resumen asesoría',
        'playable_advisory': 'Tabla asesoría jugable +EV',
        'watchlist_advisory': 'Tabla watchlist valor',
        'prediction_only_advisory': 'Tabla solo prediccion',
        'blocked_advisory': 'Filas bloqueadas por razon',
        'hold_advisory': 'Tabla hold de sportsbook',
        'line_shopping_advisory': 'Tabla mejor precio line-shopping',
        'stale_advisory': 'Tabla alertas linea vieja',
        'conflict_advisory': 'Tabla duplicado/conflicto',
        'validation_advisory': 'Validacion seguridad prueba',
        'fresh_slate_readiness': 'Preparacion de slate fresco',
        'fresh_slate_readiness_details': 'Detalles de preparacion de slate fresco',
        'readiness_score': 'Puntaje de preparacion',
        'readiness_status': 'Estado de preparacion',
    },
}

RESEARCH_TEST_IGNORED_BLOCKERS = {
    'watch_only', 'research_only', 'no_positive_value', 'no_eligible_stake', 'invalid_robust_price', 'invalid_price_range_risk',
    'missing_decimal_price', 'missing_bookmaker_or_odds_source', 'invalid_decimal_price',
    'negative_model_edge', 'negative_expected_value', 'robust_ev_below_0', 'robust_profit80_below_0',
    'strict_robust_ev_below_1_5pct', 'price_range_risk_too_high', 'price_range_risk_above_profit_mode_limit',
}
HANDOFF_KEYS = [
    'pro_predictor_latest_rows',
    'pro_predictor_high_confidence_rows',
    'ara_latest_predictions',
    'what_are_the_odds_latest_rows',
    'odds_lock_pro_locked_rows',
    'public_proof_dashboard_refresh_rows',
]


def t(key: str) -> str:
    return TEXT.get(LANG, TEXT['en']).get(key, TEXT['en'].get(key, key))


def pct(value: float | None) -> str:
    return 'N/A' if value is None else f'{value * 100:.1f}%'


def display_frame(frame: pd.DataFrame) -> pd.DataFrame:
    return localize_dataframe(frame, LANG)


def csv_link(label: str, frame: pd.DataFrame, filename: str) -> None:
    data = base64.b64encode(frame.to_csv(index=False).encode('utf-8')).decode('ascii')
    st.markdown(
        f'<a href="data:text/csv;base64,{data}" download="{html.escape(filename)}" '
        f'style="display:block;text-align:center;background:#ef5350;color:white;'
        f'padding:.75rem 1rem;border-radius:.45rem;text-decoration:none;font-weight:700;">'
        f'{html.escape(label)}</a>',
        unsafe_allow_html=True,
    )


def save_to_local_storage(frame: pd.DataFrame, *, source_label: str) -> None:
    if frame.empty:
        return
    try:
        store = LocalStorage()
        keys = store.save_rows(frame.to_dict('records'))
        if store.using_sqlite:
            st.caption(f"{t('local_sqlite_updated')}: {len(keys)} {t('rows').lower()}")
        else:
            st.caption(f"{t('local_csv_updated')}: {len(keys)} {t('rows').lower()}")
    except Exception as exc:
        display_source = localize_value(source_label, LANG)
        st.warning(f"{t('local_storage_save_skipped')} {display_source}: {exc}")


def rows_from_sources(workspace_id: str) -> tuple[str, list[dict[str, Any]]]:
    for key in HANDOFF_KEYS:
        rows = session_rows(st.session_state, key, workspace_id)
        if not rows.empty:
            return key, rows.to_dict('records')
    key, rows = load_first_available(HANDOFF_KEYS, workspace_id)
    if rows:
        return f'local:{key}', workspace_rows(rows, workspace_id).to_dict('records')
    return '', []


def read_inputs(workspace_id: str) -> tuple[str, pd.DataFrame]:
    label, rows = rows_from_sources(workspace_id)
    use_session = st.checkbox(t('use_session'), value=bool(rows))
    frames: list[pd.DataFrame] = []
    names: list[str] = []
    if use_session and rows:
        frames.append(pd.DataFrame(rows))
        names.append(label or 'saved_rows')
    uploads = st.file_uploader(t('upload'), type=['csv'], accept_multiple_files=True, key=f'odds_lock_upload_{workspace_id}')
    if uploads:
        for upload in uploads:
            try:
                frame = pd.read_csv(upload)
                if frame.empty or len(workspace_rows(frame, workspace_id)) != len(frame):
                    raise ValueError('CSV vacío o de otro espacio' if LANG == 'es' else 'Empty CSV or different workspace')
                frame['source_file'] = upload.name
                frames.append(frame)
                names.append(upload.name)
            except Exception as exc:
                st.error(f'{upload.name}: {exc}')
                st.stop()
    if not frames:
        return '', pd.DataFrame()
    return ', '.join(names), pd.concat(frames, ignore_index=True, sort=False)


def has_proof_fields(frame: pd.DataFrame) -> bool:
    return not frame.empty and {'proof_id', 'locked_at_utc'}.issubset(set(frame.columns))


def numeric_best(frame: pd.DataFrame, names: list[str]) -> pd.Series:
    for name in names:
        if name in frame.columns:
            values = pd.to_numeric(frame[name], errors='coerce')
            if values.notna().any():
                if 'prob' in name.lower():
                    values = values.where(values <= 1.0, values / 100.0)
                return values
    return pd.Series(index=frame.index, dtype=float)


def shortlist_frame(frame: pd.DataFrame, *, use_shortlist: bool, max_rows: int, min_probability: float, min_score: float) -> pd.DataFrame:
    if frame.empty or not use_shortlist:
        return frame
    out = frame.copy()
    probability = numeric_best(out, ['model_probability', 'model_probability_clean', 'final_probability', 'probability', 'confidence_probability'])
    score = numeric_best(out, ['agent_score', 'scanner_strength_score', 'confidence_score', 'score'])
    if probability.notna().any():
        out['_shortlist_probability'] = probability
        out = out[out['_shortlist_probability'].fillna(0.0) >= float(min_probability)]
    if not out.empty and score.notna().any():
        out['_shortlist_score'] = score.reindex(out.index)
        out = out[out['_shortlist_score'].fillna(0.0) >= float(min_score)]
    sort_cols = [col for col in ['_shortlist_score', '_shortlist_probability', 'agent_score', 'scanner_strength_score', 'model_edge'] if col in out.columns]
    if sort_cols and not out.empty:
        out = out.sort_values(sort_cols, ascending=False, na_position='last')
    if int(max_rows) > 0:
        out = out.head(int(max_rows))
    return out.drop(columns=[col for col in ['_shortlist_probability', '_shortlist_score'] if col in out.columns], errors='ignore')


def split_blockers(value: Any) -> list[str]:
    text = safe_text(value)
    return [] if not text else [item.strip() for item in text.split(';') if item.strip()]


def research_remaining_blockers(row: Mapping[str, Any]) -> list[str]:
    return [item for item in split_blockers(row.get('lock_blockers')) if item not in RESEARCH_TEST_IGNORED_BLOCKERS]


def research_ignored_blockers(row: Mapping[str, Any]) -> list[str]:
    return [item for item in split_blockers(row.get('lock_blockers')) if item in RESEARCH_TEST_IGNORED_BLOCKERS]


def apply_research_mode(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    out = frame.copy()
    remaining, ignored, ready = [], [], []
    for row in out.to_dict(orient='records'):
        remaining_blockers = research_remaining_blockers(row)
        remaining.append('; '.join(remaining_blockers))
        ignored.append('; '.join(research_ignored_blockers(row)))
        ready.append(not remaining_blockers)
    out['research_lock_blockers'] = remaining
    out['ignored_value_blockers'] = ignored
    out['research_lock_ready'] = ready
    return out


def _safe_float(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(parsed):
        return None
    return parsed


def _first_float(row: Mapping[str, Any], names: list[str]) -> float | None:
    for name in names:
        value = _safe_float(row.get(name))
        if value is not None:
            return value
    return None


def research_stake_units(row: Mapping[str, Any], *, max_units: float) -> float:
    incoming = _first_float(row, ['stake_units', 'recommended_stake_units'])
    if incoming is None:
        incoming = 1.0
    return round(max(0.0, min(float(max_units), incoming)), 2)


def research_lock_rows(frame: pd.DataFrame, *, analyst: str, max_units: float, workspace_id: str) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame()
    locked_time = now_utc()
    locked_dt = parse_datetime_utc(locked_time)
    rows = []
    for row in frame.to_dict(orient='records'):
        if research_remaining_blockers(row) or lock_status(row, locked_at=locked_dt) != 'locked_before_start':
            continue
        item = dict(row)
        original_blockers = split_blockers(item.get('lock_blockers'))
        item['locked_at_utc'] = locked_time
        item['analyst'] = analyst or 'private_analyst'
        item['test_window_id'] = workspace_id
        item['ledger_type'] = 'research_test_future_only'
        item['official_ev_pick'] = False
        item['official_lock_blockers'] = '; '.join(original_blockers)
        item['ignored_value_blockers'] = '; '.join(research_ignored_blockers(item))
        item['lock_blockers'] = ''
        item['official_lock_ready'] = False
        item['research_lock_ready'] = True
        item['stake_units'] = research_stake_units(item, max_units=max_units)
        item['proof_status'] = lock_status(item, locked_at=locked_dt)
        item['public_confidence'] = 'Research/Test'
        item['public_reason'] = 'Accuracy test lock; value blockers ignored. Not an official +EV pick.'
        item['profit_units'] = profit_units(item)
        item['proof_hash'] = proof_hash(item)
        item['proof_id'] = proof_id_from_hash(item['proof_hash'])
        rows.append(item)
    return pd.DataFrame(rows)


def mark_official_locked(frame: pd.DataFrame, workspace_id: str) -> pd.DataFrame:
    if frame.empty:
        return frame
    out = frame.copy()
    out['test_window_id'] = workspace_id
    out['ledger_type'] = 'official_plus_ev_future_only'
    out['official_ev_pick'] = True
    return out


def publish_locked_rows(locked: pd.DataFrame, *, source_label: str, workspace_id: str) -> pd.DataFrame:
    if locked.empty:
        return pd.DataFrame()
    try:
        final = save_persistent_ledger(locked, workspace_id=workspace_id)
    except (OSError, ValueError):
        st.error('No se pudo guardar el registro. Revisa el almacenamiento.' if LANG == 'es'
                 else 'Could not save the ledger. Check the workspace and storage.')
        st.stop()
    records = final.to_dict('records')
    for key in ['odds_lock_pro_locked_rows', 'public_proof_dashboard_refresh_rows', 'ara_latest_predictions']:
        st.session_state[key] = records
    save_held_rows('ara_latest_predictions', records, workspace_id)
    st.session_state['ara_latest_predictions_source'] = f'Odds Lock Pro {source_label}:{workspace_id}'
    save_to_local_storage(final, source_label=source_label)
    return final


def blocker_summary(frame: pd.DataFrame, column: str = 'lock_blockers') -> pd.DataFrame:
    if frame.empty or column not in frame.columns:
        return pd.DataFrame()
    counts: dict[str, int] = {}
    for value in frame[column].fillna('').astype(str):
        for item in value.split(';'):
            key = item.strip()
            if key:
                counts[key] = counts.get(key, 0) + 1
    return pd.DataFrame([{'blocker': key, 'rows': value} for key, value in sorted(counts.items(), key=lambda item: (-item[1], item[0]))])


def show_blocked_diagnostics(frame: pd.DataFrame, *, blocker_column: str) -> None:
    if frame.empty:
        st.info(t('no_review_rows'))
        return
    blocked = blocker_summary(frame, column=blocker_column)
    if not blocked.empty:
        st.subheader(t('blocker_summary'))
        st.dataframe(display_frame(blocked), use_container_width=True, hide_index=True)
    cols = [col for col in ['event', 'sport', 'market_type', 'prediction', 'model_probability', 'decimal_price', 'bookmaker', 'odds_source', 'event_start_utc', 'agent_decision', 'lock_ready', 'prelock_status', 'lock_blockers', 'research_lock_blockers', 'ignored_value_blockers'] if col in frame.columns]
    st.subheader(t('blocked_preview'))
    st.dataframe(display_frame(frame[cols] if cols else frame), use_container_width=True, hide_index=True)


def show_candidates(frame: pd.DataFrame) -> None:
    cols = [col for col in ['event', 'sport', 'market_type', 'prediction', 'model_probability', 'decimal_price', 'bookmaker', 'odds_source', 'agent_decision', 'agent_score', 'scanner_strength_score', 'model_edge', 'stake_units', 'prelock_status', 'official_lock_ready', 'research_lock_ready', 'research_lock_blockers', 'ignored_value_blockers', 'public_confidence', 'public_reason'] if col in frame.columns]
    st.dataframe(display_frame(frame[cols] if cols else frame), use_container_width=True, hide_index=True)


def show_dynamic_odds_shadow_panel(frame: pd.DataFrame, *, workspace_id: str) -> None:
    st.subheader(t('dynamic_odds_shadow'))
    st.warning(t('dynamic_odds_warning'))
    rows = frame.to_dict('records') if not frame.empty else []
    if frame.empty:
        st.info(t('dynamic_odds_empty'))
    else:
        shadow_rows = build_dynamic_odds_shadow_rows(rows)
        shadow_frame = pd.DataFrame(shadow_rows)
        st.dataframe(display_frame(shadow_frame), use_container_width=True, hide_index=True)
    st.json(dynamic_odds_shadow_safety_summary())
    render_dynamic_odds_control_panel(
        rows,
        workspace_id=workspace_id,
        language=LANG,
        panel_key_prefix='odds_lock_pro_dynamic_odds_shadow',
    )


def show_advisory_table(title: str, frame: pd.DataFrame, *, note: str | None = None) -> None:
    st.subheader(title)
    if note:
        st.caption(note)
    if frame.empty:
        st.info(t('advisory_empty'))
    else:
        st.dataframe(display_frame(frame), use_container_width=True, hide_index=True)


def show_advisory_odds_value_panel(frame: pd.DataFrame, *, workspace_id: str) -> None:
    source = frame.copy(deep=True) if not frame.empty else pd.DataFrame()
    st.subheader(t('advisory_odds_value'))
    st.warning(ADVISORY_WARNING)
    st.info(SAFETY_CONFIRMATION)
    st.json({
        'advisory_odds_value_only': True,
        'proof_history_mutation': 'FORBIDDEN',
        'official_model_probability_change': 'FORBIDDEN',
        'official_EV_change': 'FORBIDDEN',
        'official_edge_change': 'FORBIDDEN',
        'lock_ready_change': 'FORBIDDEN',
        'publish_ready_change': 'FORBIDDEN',
        'locked_ledger_change': 'FORBIDDEN',
        'places_bets': False,
        'live_application': 'OFF',
        'applied_live_count': 0,
        'advisory_rows_feed_official_lock_buttons': False,
    })
    if source.empty:
        st.info(t('advisory_empty'))
        return
    advisory = advisory_frame(source)
    readiness = fresh_slate_readiness_check(advisory)
    st.subheader(t('fresh_slate_readiness'))
    readiness_cols = st.columns(2)
    readiness_cols[0].metric(t('readiness_score'), f"{readiness['readiness_score']}/100")
    readiness_cols[1].metric(t('readiness_status'), readiness['readiness_status'])
    st.info(readiness.get('recommended_next_action', 'Review advisory tables.'))
    with st.expander(t('fresh_slate_readiness_details'), expanded=True):
        st.json(readiness)
    counts = advisory_summary_counts(advisory)
    metric_cols = st.columns(10)
    metric_cols[0].metric('Rows', counts['total_advisory_rows'])
    metric_cols[1].metric('Playable +EV', counts['PLAYABLE_PLUS_EV'])
    metric_cols[2].metric('Watchlist', counts['WATCHLIST_VALUE'])
    metric_cols[3].metric('Prediction-only', counts['PREDICTION_ONLY_NOT_PLUS_EV'])
    metric_cols[4].metric('Blocked', counts['blocked_rows'])
    metric_cols[5].metric('Stale', counts['stale_rows'])
    metric_cols[6].metric('Unknown', counts['unknown_freshness_rows'])
    metric_cols[7].metric('Complete', counts['complete_markets'])
    metric_cols[8].metric('Incomplete', counts['incomplete_markets'])
    metric_cols[9].metric('Best prices', counts['best_price_opportunities'])

    show_advisory_table(t('playable_advisory'), playable_table(advisory))
    show_advisory_table(t('watchlist_advisory'), watchlist_table(advisory))
    show_advisory_table(t('prediction_only_advisory'), prediction_only_table(advisory), note=t('advisory_prediction_only_note'))
    show_advisory_table(t('blocked_advisory'), blocked_reason_summary(advisory))
    show_advisory_table(t('hold_advisory'), sportsbook_hold_summary(advisory))
    show_advisory_table(t('line_shopping_advisory'), line_shopping_summary(advisory))
    show_advisory_table(t('stale_advisory'), stale_line_summary(advisory))
    show_advisory_table(t('conflict_advisory'), duplicate_conflict_summary(advisory))

    validation = validate_advisory_rows(source)
    st.subheader(t('validation_advisory'))
    proof_result = validation.get('proof_safety_check_result', {})
    if proof_result.get('passed') is False:
        st.warning(f"Proof-safety validation failed: {proof_result.get('violations', [])}")
    else:
        st.success('Proof-safety validation passed.')
    st.json(validation)
    csv_link(t('download_advisory_csv'), advisory_csv_frame(advisory), f'advisory_odds_value_{workspace_id}.csv')
    st.subheader(t('advisory_report'))
    st.text_area(t('advisory_report'), value=advisory_report_text(advisory), height=360)


def exposure_summary(frame: pd.DataFrame, *, daily_limit_units: float, sport_limit_units: float) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=['scope', 'stake_units', 'limit_units', 'status'])
    stake = pd.to_numeric(frame.get('stake_units', pd.Series(dtype=float)), errors='coerce').fillna(0.0)
    rows = [{'scope': 'daily_total', 'stake_units': round(float(stake.sum()), 4), 'limit_units': float(daily_limit_units), 'status': 'ok' if float(stake.sum()) <= float(daily_limit_units) else 'over_limit'}]
    if 'sport' in frame.columns:
        tmp = frame.copy()
        tmp['_stake_units_numeric'] = stake
        for sport, group in tmp.groupby('sport', dropna=False):
            total = float(group['_stake_units_numeric'].sum())
            rows.append({'scope': f'sport:{safe_text(sport) or "unknown"}', 'stake_units': round(total, 4), 'limit_units': float(sport_limit_units), 'status': 'ok' if total <= float(sport_limit_units) else 'over_limit'})
    return pd.DataFrame(rows)


st.title(t('title'))
st.caption(t('caption'))
st.info(t('info'))
st.caption(t('saved_note'))

with st.expander(t('input'), expanded=True):
    workspace_input = st.text_input(t('test_window'), value=st.session_state.get('aba_test_window_id', 'test_01'), help=t('test_window_help'))
    workspace_id = normalize_workspace_id(workspace_input)
    select_workspace(st.session_state, workspace_id)
    source_name, raw = read_inputs(workspace_id)
    include_watch = st.checkbox(t('include_watch'), value=True)
    analyst = st.text_input(t('analyst'), value='ABA Signal Pro · Powered by Reparodynamics')
    max_units = st.number_input(t('max_units'), min_value=0.25, max_value=10.0, value=1.0, step=0.25)
    daily_limit = st.number_input(t('daily_exposure_limit'), min_value=0.25, max_value=500.0, value=500.0, step=5.0)
    sport_limit = st.number_input(t('per_sport_exposure_limit'), min_value=0.25, max_value=500.0, value=500.0, step=5.0)

persistent_locked = load_persistent_ledger(workspace_id=workspace_id)
normalized_for_upload = normalize_frame(raw) if not raw.empty else pd.DataFrame()
uploaded_locked = filter_locked_proof_rows(normalized_for_upload) if not normalized_for_upload.empty and has_proof_fields(normalized_for_upload) else pd.DataFrame()

if raw.empty and persistent_locked.empty:
    st.caption(f"{t('source')}: {t('none')}")
    st.caption(f"{t('active_test_ledger')}: {workspace_id}")
    st.warning(t('no_rows'))
    st.stop()

st.caption(f"{t('source')}: {source_name or t('persistent_ledger')}")
st.caption(f"{t('active_test_ledger')}: {workspace_id}")

normalized = normalized_for_upload
if not normalized.empty:
    with st.expander(t('shortlist'), expanded=True):
        c1, c2, c3, c4 = st.columns(4)
        use_shortlist = c1.checkbox(t('use_shortlist'), value=False)
        max_shortlist = c2.number_input(t('max_shortlist'), min_value=1, max_value=500, value=500, step=5)
        min_shortlist_prob = c3.number_input(t('min_shortlist_prob'), min_value=0.0, max_value=0.99, value=0.00, step=0.01)
        min_shortlist_score = c4.number_input(t('min_shortlist_score'), min_value=0.0, max_value=100.0, value=0.0, step=1.0)
    working = shortlist_frame(normalized, use_shortlist=bool(use_shortlist), max_rows=int(max_shortlist), min_probability=float(min_shortlist_prob), min_score=float(min_shortlist_score))
    review_rows = prepare_lock_candidates(working, max_units=float(max_units), include_watch=include_watch, strict=False, require_future=True)
    review_rows = apply_research_mode(review_rows)
else:
    working = pd.DataFrame()
    review_rows = pd.DataFrame()

official_candidates = review_rows[review_rows.get('official_lock_ready', pd.Series(dtype=bool)).fillna(False)].copy() if not review_rows.empty else pd.DataFrame()
research_candidates = review_rows[review_rows.get('research_lock_ready', pd.Series(dtype=bool)).fillna(False)].copy() if not review_rows.empty else pd.DataFrame()
active_locked = merge_ledgers(persistent_locked, uploaded_locked)

status_cols = st.columns(6)
status_cols[0].metric(t('input_rows'), int(len(normalized)))
status_cols[1].metric(t('persistent_rows'), int(len(persistent_locked)))
status_cols[2].metric(t('reviewed'), int(len(review_rows)))
status_cols[3].metric(t('research_candidates'), int(len(research_candidates)))
status_cols[4].metric(t('official_candidates'), int(len(official_candidates)))
status_cols[5].metric(t('uploaded_locked'), int(len(uploaded_locked)))

button_cols = st.columns(2)
research_clicked = button_cols[0].button(t('lock_research'), type='primary', use_container_width=True, disabled=research_candidates.empty)
official_clicked = button_cols[1].button(t('lock'), type='secondary', use_container_width=True, disabled=official_candidates.empty)

if research_clicked:
    locked = research_lock_rows(research_candidates, analyst=analyst, max_units=float(max_units), workspace_id=workspace_id)
    if locked.empty:
        st.error(t('research_lock_not_created'))
        show_blocked_diagnostics(review_rows, blocker_column='research_lock_blockers')
    else:
        active_locked = publish_locked_rows(locked, source_label=t('research_test_source'), workspace_id=workspace_id)
        st.success(f"{t('research_lock_created')}: {len(locked)} / {t('saved_rows')} {len(active_locked)}")

if official_clicked:
    locked = lock_rows(working, analyst=analyst, max_units=float(max_units), include_watch=include_watch, strict=True, require_future=True)
    locked = mark_official_locked(locked, workspace_id)
    if locked.empty:
        st.error(t('lock_not_created'))
        show_blocked_diagnostics(review_rows, blocker_column='lock_blockers')
    else:
        active_locked = publish_locked_rows(locked, source_label=t('official_ev_source'), workspace_id=workspace_id)
        st.success(f"{t('lock_created')}: {len(locked)} / {t('saved_rows')} {len(active_locked)}")

summary = summarize_locked_picks(active_locked)
audit = proof_audit_summary(active_locked)
health_frame_source = active_locked if not active_locked.empty else (research_candidates if not research_candidates.empty else official_candidates)

cols = st.columns(8)
cols[0].metric(t('rows'), summary['locked_picks'])
cols[1].metric(t('resolved'), summary['resolved_picks'])
cols[2].metric(t('record'), f"{summary['wins']}-{summary['losses']}")
cols[3].metric(t('hit_rate'), pct(summary['hit_rate']))
cols[4].metric(t('units'), summary['profit_units'])
cols[5].metric(t('roi'), pct(summary['roi']))
cols[6].metric(t('valid'), summary['valid_before_start'])
cols[7].metric(t('proof_quality'), f"{audit['proof_quality_score']}/100")

st.subheader(t('handoff'))
st.dataframe(display_frame(page_health_frame(health_frame_source, page='what_are_the_odds')), use_container_width=True, hide_index=True)

dynamic_shadow_source = review_rows if not review_rows.empty else (active_locked if not active_locked.empty else normalized)
with st.expander(t('dynamic_odds_shadow'), expanded=True):
    show_dynamic_odds_shadow_panel(dynamic_shadow_source, workspace_id=workspace_id)

tabs = st.tabs([t('research_candidates_tab'), t('official_candidates_tab'), t('locked'), t('dashboard'), t('reports'), t('exposure'), t('client'), t('advisory_odds_value')])

with tabs[0]:
    if research_candidates.empty:
        st.warning(t('no_research_candidates'))
        show_blocked_diagnostics(review_rows, blocker_column='research_lock_blockers')
    else:
        show_candidates(research_candidates)

with tabs[1]:
    if official_candidates.empty:
        st.warning(t('no_official_candidates'))
        show_blocked_diagnostics(review_rows, blocker_column='lock_blockers')
    else:
        show_candidates(official_candidates)

with tabs[2]:
    if active_locked.empty:
        st.warning(t('no_locked'))
    else:
        st.dataframe(display_frame(active_locked), use_container_width=True, hide_index=True)
        csv_link(t('download_locked'), active_locked, f'odds_lock_pro_locked_ledger_{workspace_id}.csv')
        if st.button(t('save_persistent'), use_container_width=True):
            saved = publish_locked_rows(active_locked, source_label='manual-save', workspace_id=workspace_id)
            st.success(f"{t('saved_persistent')}: {workspace_id} / {len(saved)} {t('rows').lower()}")

with tabs[3]:
    st.json({**summary, **audit})
    by_sport = performance_by_group(active_locked, 'sport')
    if not by_sport.empty:
        st.subheader(t('by_sport'))
        st.dataframe(display_frame(by_sport), use_container_width=True, hide_index=True)
    by_market = performance_by_group(active_locked, 'market_type')
    if not by_market.empty:
        st.subheader(t('by_market'))
        st.dataframe(display_frame(by_market), use_container_width=True, hide_index=True)

with tabs[4]:
    report_language = st.radio(t('report_language'), ['English', 'Español'], horizontal=True, index=0 if LANG == 'en' else 1)
    public_only = st.checkbox(t('public_only'), value=True, key='report_public_only')
    report_text = daily_report(active_locked, language=report_language, public_only=public_only)
    st.text_area(t('report'), value=report_text, height=360)

with tabs[5]:
    exposure = exposure_summary(active_locked, daily_limit_units=float(daily_limit), sport_limit_units=float(sport_limit))
    st.dataframe(display_frame(exposure), use_container_width=True, hide_index=True)

with tabs[6]:
    public_only_client = st.checkbox(t('public_only'), value=True, key='client_public_only')
    client = client_view(active_locked, public_only=public_only_client)
    st.dataframe(display_frame(client), use_container_width=True, hide_index=True)
    csv_link(t('download_client'), client, f'odds_lock_pro_client_view_{workspace_id}.csv')

with tabs[7]:
    show_advisory_odds_value_panel(dynamic_shadow_source, workspace_id=workspace_id)
