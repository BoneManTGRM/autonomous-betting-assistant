from __future__ import annotations

import hashlib
from typing import Any, Mapping

import pandas as pd
import streamlit as st

from autonomous_betting_agent.commercial_platform_tools import (
    filter_locked_proof_rows, load_persistent_ledger, merge_ledgers, normalize_workspace_id,
    save_persistent_ledger, select_workspace, workspace_rows,
)
from autonomous_betting_agent.odds_lock_tools import now_utc
from autonomous_betting_agent.row_normalizer import normalize_frame, safe_text
from autonomous_betting_agent.sidebar_nav import render_app_sidebar

st.set_page_config(page_title='Save Locked Upload', layout='wide')
render_app_sidebar('save_locked_upload', language_key='save_locked_upload_language', selector='radio')


def _clean(value: Any) -> str:
    return ' '.join(str(value or '').lower().replace('-', ' ').replace('_', ' ').split())


def _stable_id(row: Mapping[str, Any]) -> str:
    parts = [
        safe_text(row.get('event_id') or row.get('game_id') or row.get('fixture_id')),
        safe_text(row.get('event') or row.get('event_name') or row.get('game') or row.get('match')),
        safe_text(row.get('sport') or row.get('sport_key') or row.get('league')),
        safe_text(row.get('market_type') or row.get('market')),
        safe_text(row.get('line_point') or row.get('line')),
        safe_text(row.get('prediction') or row.get('pick') or row.get('selection')),
        safe_text(row.get('event_start_utc') or row.get('commence_time') or row.get('start')),
    ]
    digest = hashlib.sha256('|'.join(_clean(part) for part in parts).encode('utf-8')).hexdigest()
    return f'LEG-{digest[:12].upper()}'


def repair_legacy_rows(frame: pd.DataFrame, *, workspace_id: str) -> pd.DataFrame:
    normalized = normalize_frame(frame)
    if normalized.empty:
        return pd.DataFrame()
    imported_at = now_utc()
    rows = []
    for row in normalized.to_dict('records'):
        item = dict(row)
        if not safe_text(item.get('event')) or not safe_text(item.get('prediction')):
            continue
        # The import is a new research record. Never backdate a lock from a
        # prediction timestamp or present a reconstructed hash as original.
        for field in ('proof_id', 'proof_hash', 'locked_at_utc'):
            item['legacy_' + field] = item.pop(field, '')
        item.update(
            proof_id=_stable_id(item), imported_at_utc=imported_at, locked_at_utc=imported_at,
            test_window_id=workspace_id, ledger_type='legacy_uploaded_research_test',
            proof_source_type='legacy_uploaded_research_test', proof_status='reconstructed',
            research_only=True, official_ev_pick=False, research_lock_ready=False, official_lock_ready=False,
            public_confidence='Legacy research only', public_reason='Original lock unverified.',
        )
        rows.append(item)
    return filter_locked_proof_rows(pd.DataFrame(rows))


st.title('Save Locked Upload')
st.caption('Import locked records. Incomplete legacy data is retained for research only.')

workspace_input = st.text_input('Workspace ID', value=st.session_state.get('aba_test_window_id', 'test_01'))
workspace_id = normalize_workspace_id(workspace_input)
select_workspace(st.session_state, workspace_id)

upload = st.file_uploader('Upload proof CSV', type=['csv'], key=f'legacy_proof_{workspace_id}')
if upload is None:
    st.info('Choose a CSV to review before saving.')
    st.stop()

try:
    raw = pd.read_csv(upload, dtype=str, keep_default_na=False)
except (OSError, ValueError):
    st.error('Could not read this CSV.')
    st.stop()
if len(workspace_rows(raw, workspace_id)) != len(raw):
    st.error('CSV contains rows from another workspace.')
    st.stop()
locked = filter_locked_proof_rows(raw)
repaired = repair_legacy_rows(raw, workspace_id=workspace_id) if locked.empty else pd.DataFrame()
rows_to_save = locked if not locked.empty else repaired
if len(rows_to_save) != len(raw):
    st.error('Separate locked and legacy records and review missing or duplicate rows before saving.')
    st.stop()
if not repaired.empty:
    st.warning('Reconstructed research only. The timestamp records this import, not the original prediction.')
existing = load_persistent_ledger(workspace_id=workspace_id)
combined = merge_ledgers(existing, rows_to_save)

cols = st.columns(5)
cols[0].metric('Uploaded rows', len(raw))
cols[1].metric('Already locked rows', len(locked))
cols[2].metric('Repaired rows', len(repaired))
cols[3].metric('Existing saved rows', len(existing))
cols[4].metric('After save total', len(combined))

if rows_to_save.empty:
    st.error('No usable rows found. The CSV is missing event/prediction data.')
    st.dataframe(raw, use_container_width=True, hide_index=True)
    st.stop()

st.dataframe(rows_to_save, use_container_width=True, hide_index=True)

if st.button('Save these rows to workspace', type='primary', use_container_width=True):
    try:
        saved = save_persistent_ledger(rows_to_save, workspace_id=workspace_id)
    except (ValueError, OSError):
        st.error('Could not save. Review the workspace and existing ledger before retrying.')
        st.stop()
    records = saved.to_dict('records') if not saved.empty else []
    for key in ['odds_lock_pro_locked_rows', 'public_proof_dashboard_refresh_rows']:
        st.session_state[key] = records
    st.success(f'Saved: {workspace_id} / {len(saved)} rows')
