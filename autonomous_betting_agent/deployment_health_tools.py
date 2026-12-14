from __future__ import annotations

import builtins
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import pandas as pd

from .api_registry_runtime_patch import BALLDONTLIE_SECRET_NAMES
from .commercial_platform_tools import DEFAULT_LEDGER_PATH, load_persistent_ledger, proof_audit_summary
from .live_odds import looks_like_placeholder_key
from .magazine_api_sources import API_SECRET_DEFS
from .sidebar_nav import CORE_TOOLS

REPO_ROOT = Path(__file__).resolve().parents[1]
CORE_PAGES = [
    *(path for _, _, path in CORE_TOOLS),
    'pages/live_scanner.py',
    'pages/what_are_the_odds.py',
    'pages/public_proof_dashboard.py',
    'pages/learn_memory_safe.py',
    'pages/subscriber_intelligence.py',
    'pages/subscriber_ledger.py',
    'pages/subscriber_export_center.py',
    'pages/local_calibration_dashboard.py',
]
OPTIONAL_PAGES = [
    'pages/pro_predictor.py',
    'pages/learn_memory.py',
    'pages/00_start_here.py',
    'pages/01_tool_command_center.py',
    'pages/02_daily_operator_checklist.py',
    'pages/03_private_beta_sales_dashboard.py',
    'pages/04_game_intelligence_center.py',
    'pages/language_settings.py',
    'pages/reset_data.py',
    'pages/deployment_health.py',
    'pages/auto_result_grader.py',
    'pages/daily_workflow.py',
    'pages/buyer_demo_mode.py',
    'pages/monthly_license_readiness.py',
]
KEY_GROUPS = {
    'Odds data': API_SECRET_DEFS['Odds API'],
    'SportsDataIO': API_SECRET_DEFS['SportsDataIO'],
    'BallDontLie (BDL)': BALLDONTLIE_SECRET_NAMES,
    'WeatherAPI': API_SECRET_DEFS['WeatherAPI'],
    'API-Football': API_SECRET_DEFS['API-Football'],
    'NewsAPI': API_SECRET_DEFS['NewsAPI'],
    'Perplexity': API_SECRET_DEFS['Perplexity'],
    'Repository save': ('GITHUB_PROOF_TOKEN', 'PROOF_GITHUB_TOKEN', 'GH_TOKEN', 'GITHUB_TOKEN'),
}


def secret_status(value: Any) -> str:
    text = str(value or '').strip()
    if not text:
        return 'missing'
    if looks_like_placeholder_key(text):
        return 'placeholder_or_invalid'
    return 'configured'


def _runtime_value(name: str) -> Any:
    # Streamlit Cloud may load the app without the optional sitecustomize bridge.
    bridge = getattr(builtins, 'get_secret', None)
    if callable(bridge):
        try:
            value = bridge(name)
            if value:
                return value
        except Exception:
            pass
    try:
        import streamlit as st
        return st.secrets.get(name, '')
    except Exception:
        return ''


def _configured(names: Sequence[str], getter: Callable[[str], Any] | None = None) -> tuple[str, str]:
    # Only return a fixed alias and a status. Never put values or exceptions in the UI.
    lookup = _runtime_value if getter is None else getter
    for name in names:
        try:
            value = str(lookup(name) or '').strip()
        except Exception:
            value = ''
        status = secret_status(value or os.getenv(name, ''))
        if status != 'missing':
            return name, status
    return names[0], 'missing'


def balldontlie_key_status() -> str:
    return _configured(BALLDONTLIE_SECRET_NAMES)[1]


def api_status_frame(getter: Callable[[str], Any] | None = None) -> pd.DataFrame:
    rows = []
    for label, names in KEY_GROUPS.items():
        name, status = _configured(names, getter)
        rows.append({'component': label, 'name': name, 'status': status})
    return pd.DataFrame(rows)


def file_status_frame(root: Path = REPO_ROOT) -> pd.DataFrame:
    rows = []
    for path in CORE_PAGES + OPTIONAL_PAGES:
        rows.append({'path': path, 'status': 'present' if (root / path).is_file() else 'missing', 'core': path in CORE_PAGES})
    return pd.DataFrame(rows)


def ledger_status(path: Path = DEFAULT_LEDGER_PATH) -> dict[str, Any]:
    ledger = load_persistent_ledger(path)
    audit = proof_audit_summary(ledger)
    return {
        'ledger_file_exists': bool(path.exists()),
        'locked_rows': int(len(ledger)),
        'proof_quality_score': audit.get('proof_quality_score', 0.0),
        'needs_review': audit.get('needs_review', 0),
        'hash_mismatch': audit.get('hash_mismatch', 0),
    }


def deployment_summary(getter: Callable[[str], Any] | None = None, root: Path = REPO_ROOT, ledger_path: Path = DEFAULT_LEDGER_PATH) -> dict[str, Any]:
    api = api_status_frame(getter)
    files = file_status_frame(root)
    ledger = ledger_status(ledger_path)
    return summarize_checks(api, files, ledger)


def summarize_checks(api: pd.DataFrame, files: pd.DataFrame, ledger: Mapping[str, Any]) -> dict[str, Any]:
    """Score the same local snapshot displayed on the page without repeating reads."""
    missing_core = int((files['core'] & files['status'].ne('present')).sum())
    odds_status = str(api.loc[api['component'].eq('Odds data'), 'status'].iloc[0]) if not api.empty else 'missing'
    score = 100
    if odds_status != 'configured':
        score -= 25
    score -= missing_core * 20
    score -= int(ledger.get('needs_review', 0)) * 5
    score -= int(ledger.get('hash_mismatch', 0)) * 10
    score = max(0, min(100, score))
    status = 'healthy' if score >= 85 else 'usable_with_warnings' if score >= 60 else 'needs_attention'
    return {'deployment_status': status, 'deployment_score': score, 'odds_data_status': odds_status, 'missing_core_pages': missing_core, **ledger}


def action_items(summary: Mapping[str, Any], language: str = 'en') -> list[str]:
    items = []
    es = language == 'es'
    if summary.get('odds_data_status') != 'configured':
        items.append('Configura la clave de cuotas en los secretos de Streamlit antes de consultar cuotas en vivo.'
                     if es else 'Set the odds key in Streamlit secrets before scanning live prices.')
    if int(summary.get('missing_core_pages', 0)) > 0:
        items.append('Restaura las páginas principales que faltan.' if es else 'Restore missing core pages.')
    if int(summary.get('hash_mismatch', 0)) > 0:
        items.append('Revisa las discrepancias de hash en la auditoría.'
                     if es else 'Review hash mismatches in the proof audit.')
    if not summary.get('locked_rows'):
        items.append('El CSV local no contiene registros bloqueados. Guarda los pronósticos antes de cada evento.'
                     if es else 'The local CSV has no locked rows. Lock forecasts before each event.')
    elif summary.get('needs_review') or float(summary.get('proof_quality_score') or 0) < 90:
        items.append('Revisa los registros señalados antes de evaluar los resultados.'
                     if es else 'Review flagged locks before evaluating results.')
    if not items:
        items.append('Verifica el acceso a los proveedores antes de usar datos en vivo.'
                     if es else 'Verify provider access before using live data.')
    return items
