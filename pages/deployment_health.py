from __future__ import annotations

import streamlit as st

from autonomous_betting_agent.deployment_health_tools import (
    action_items,
    api_status_frame,
    file_status_frame,
    ledger_status,
    summarize_checks,
)
from autonomous_betting_agent.tool_sidebar import render_tool_sidebar

st.set_page_config(page_title='Deployment Health', layout='wide')
LANG = 'es' if st.sidebar.selectbox('Language / Idioma', ['English', 'Español'], key='deployment_health_language') == 'Español' else 'en'
render_tool_sidebar('deployment_health', 'Español' if LANG == 'es' else 'English')

TEXT = {
    'en': {
        'title': 'Deployment Health',
        'caption': 'The setup score checks core pages, odds key configuration and the local proof CSV. Forecast accuracy is measured separately.',
        'api': 'Integration settings',
        'pages': 'Page inventory',
        'ledger': 'Local proof CSV',
        'actions': 'Action items',
        'score': 'Setup score',
        'status': 'Setup status',
        'locked': 'Locked rows',
        'quality': 'Proof quality',
        'review': 'Needs review',
        'note': 'Configured means a key is present and passed a basic format check. This page makes no provider requests and cannot confirm access.',
        'healthy': 'Checks passed',
        'usable_with_warnings': 'Review warnings',
        'needs_attention': 'Action needed',
        'configured': 'Configured',
        'placeholder_or_invalid': 'Placeholder or invalid',
        'missing': 'Missing',
        'present': 'Present',
        'component': 'Integration',
        'name': 'Setting',
        'state': 'Status',
        'path': 'Page',
        'core': 'Core',
        'Odds data': 'Odds data',
        'Repository save': 'Repository save',
        'csv_scope': 'These counts cover the default local CSV only. Forecast Accuracy reads a separate local database.',
        'ledger_file_exists': 'File exists',
        'hash_mismatch': 'Hash mismatches',
    },
    'es': {
        'title': 'Salud del despliegue',
        'caption': 'El puntaje de configuración evalúa las páginas principales, la clave de cuotas y el CSV local. La precisión de los pronósticos se mide por separado.',
        'api': 'Configuración de integraciones',
        'pages': 'Inventario de páginas',
        'ledger': 'CSV local de registros',
        'actions': 'Acciones recomendadas',
        'score': 'Puntaje de configuración',
        'status': 'Estado de la configuración',
        'locked': 'Registros bloqueados',
        'quality': 'Calidad de los registros',
        'review': 'Por revisar',
        'note': 'Una clave configurada está presente y pasó una revisión básica del formato. Esta página no consulta a los proveedores ni confirma el acceso.',
        'healthy': 'Revisión aprobada',
        'usable_with_warnings': 'Revisa las advertencias',
        'needs_attention': 'Requiere atención',
        'configured': 'Configurada',
        'placeholder_or_invalid': 'De ejemplo o inválida',
        'missing': 'Falta',
        'present': 'Presente',
        'component': 'Integración',
        'name': 'Variable',
        'state': 'Estado',
        'path': 'Página',
        'core': 'Principal',
        'Odds data': 'Datos de cuotas',
        'Repository save': 'Guardado en el repositorio',
        'csv_scope': 'Estas cifras solo incluyen el CSV local predeterminado. Precisión de pronósticos usa una base de datos local independiente.',
        'ledger_file_exists': 'Existe el archivo',
        'hash_mismatch': 'Hashes que no coinciden',
    },
}


def t(key: str) -> str:
    return TEXT[LANG].get(key, key)


api = api_status_frame()
files = file_status_frame()
ledger = ledger_status()
summary = summarize_checks(api, files, ledger)

st.title(t('title'))
st.caption(t('caption'))
st.write(f"**{t('status')}** · {t(summary['deployment_status'])}")
cols = st.columns(4)
cols[0].metric(t('score'), f"{summary['deployment_score']}/100")
cols[1].metric(t('locked'), ledger['locked_rows'])
cols[2].metric(t('quality'), ledger['proof_quality_score'] if ledger['locked_rows'] else '—')
cols[3].metric(t('review'), ledger['needs_review'])
st.caption(t('csv_scope'))

st.subheader(t('actions'))
for item in action_items(summary, LANG):
    st.write(f'- {item}')

st.subheader(t('api'))
st.info(t('note'))
api['component'] = api['component'].map(t)
api['status'] = api['status'].map(t)
st.dataframe(api.rename(columns={'component': t('component'), 'name': t('name'), 'status': t('state')}),
             width='stretch', hide_index=True)

st.subheader(t('pages'))
files['status'] = files['status'].map(t)
st.dataframe(files.rename(columns={'path': t('path'), 'status': t('state'), 'core': t('core')}),
             width='stretch', hide_index=True)

st.subheader(t('ledger'))
st.json({t(key): ledger[key] for key in ('ledger_file_exists', 'hash_mismatch')})
