"""Streamlit setup checks use a local CSV and synthetic key values only."""
from __future__ import annotations

import builtins
from pathlib import Path

import pytest
import requests
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import deployment_health_tools as health
from autonomous_betting_agent.sidebar_nav import CORE_TOOLS

ROOT = Path(__file__).resolve().parents[1]
VALUE = 'synthetic-key-2026-for-tests'
PLACEHOLDER = 'your_odds_api_key_here'


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch):
    def no_requests(*args, **kwargs):
        pytest.fail('Deployment Health must not query an integration')
    monkeypatch.setattr(requests.sessions.Session, 'request', no_requests)
    monkeypatch.delattr(builtins, 'get_secret', raising=False)
    for aliases in health.KEY_GROUPS.values():
        for name in aliases:
            monkeypatch.delenv(name, raising=False)


def test_current_app_inventory_includes_real_scanner_and_reporting_pages(tmp_path):
    required = {path for _, _, path in CORE_TOOLS} | {
        'pages/live_scanner.py', 'pages/pro_predictor_volume.py', 'pages/report_studio.py',
        'pages/local_calibration_dashboard.py', 'pages/subscriber_intelligence.py',
        'pages/subscriber_export_center.py', 'pages/subscriber_ledger.py',
    }
    files = health.file_status_frame()
    assert required <= set(files.loc[files.core, 'path'])
    assert files.path.is_unique and files.status.eq('present').all()
    report = health.deployment_summary({'ODDS_API_KEY': VALUE}.get, ledger_path=tmp_path / 'missing.csv')
    assert report['missing_core_pages'] == 0
    assert report['deployment_score'] == 100
    assert report['locked_rows'] == 0
    assert any('no locked rows' in line for line in health.action_items(report))


@pytest.mark.parametrize('missing', ['live_scanner', 'report_studio', 'subscriber_export_center', 'local_calibration_dashboard'])
def test_a_genuinely_missing_core_page_still_reduces_score(tmp_path, missing):
    (tmp_path / 'pages').mkdir()
    for path in health.CORE_PAGES:
        if path != f'pages/{missing}.py':
            (tmp_path / path).touch()
    (tmp_path / 'pages/scanner_pro.py').touch()
    report = health.deployment_summary({'THE_ODDS_API_KEY': VALUE}.get, root=tmp_path, ledger_path=tmp_path / 'none.csv')
    assert report['missing_core_pages'] == 1
    assert report['deployment_score'] == 80
    assert 'Restore missing core pages.' in health.action_items(report)


@pytest.mark.parametrize('name', ['SPORTS_DATA_IO_API_KEY', 'SPORTSDATA_API_KEY', 'BDL_API_KEY',
                                  'BALLDONTLIE_KEY', 'GITHUB_PROOF_TOKEN', 'WEATHER_API_KEY'])
def test_supported_alias_is_reported_without_any_secret_value(name):
    api = health.api_status_frame({name: VALUE}.get)
    assert api.loc[api.status == 'configured', 'name'].tolist() == [name]
    assert VALUE not in api.to_csv(index=False)


def test_health_page_checks_streamlit_values_once_and_never_displays_them(monkeypatch, tmp_path):
    local_ledger = health.ledger_status
    monkeypatch.setattr(health, 'ledger_status', lambda: local_ledger(tmp_path / 'absent.csv'))
    app = AppTest.from_file(str(ROOT / 'pages/deployment_health.py'))
    app.secrets['ODDS_API_KEY'] = PLACEHOLDER
    app.secrets['BDL_API_KEY'] = VALUE
    app.run(timeout=20)
    assert not app.exception
    assert app.metric[0].value == '75/100'
    assert app.metric[2].value == '—'
    assert 'cannot confirm access' in app.info[0].value
    settings = app.dataframe[0].value.set_index('Setting')
    assert settings.loc['ODDS_API_KEY', 'Status'] == 'Placeholder or invalid'
    assert settings.loc['BDL_API_KEY', 'Status'] == 'Configured'
    text = '\n'.join(str(item.value) for kind in ('info', 'markdown', 'metric', 'dataframe', 'caption')
                     for item in app.get(kind))
    assert 'Review warnings' in text
    assert PLACEHOLDER not in text and VALUE not in text
    app.selectbox(key='deployment_health_language').select('Español').run(timeout=20)
    assert not app.exception
    assert 'ni confirma el acceso' in app.info[0].value
    assert 'Revisa las advertencias' in '\n'.join(item.value for item in app.markdown)
    assert app.dataframe[0].value.set_index('Variable').loc['ODDS_API_KEY', 'Estado'] == 'De ejemplo o inválida'
