"""Verify only the sports catalog loads when the scanner opens."""
from pathlib import Path
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import live_odds


@pytest.fixture
def scanner(monkeypatch):
    for name in ('ODDS_API_KEY', 'THE_ODDS_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'pages/live_scanner.py'), default_timeout=30)
    catalog = Mock(return_value=[live_odds.SportInfo('tennis_x', 'Tennis', 'Fixture', '', True, False)])
    scan = Mock(side_effect=AssertionError('Page load must never request prices.'))
    monkeypatch.setattr(live_odds, 'list_sports', catalog)
    monkeypatch.setattr(live_odds, 'scan_market', scan)
    yield app, catalog
    scan.assert_not_called()


@pytest.mark.parametrize('key', ['ODDS_API_KEY', 'THE_ODDS_API_KEY'])
def test_scanner_understands_both_secret_names(scanner, key):
    app, catalog = scanner
    token = 'SYNTHETIC_ONLY_123456789'
    app.secrets[key] = token
    app.run()
    assert not app.exception
    catalog.assert_called_once_with(token, include_all=False)
    assert 'Supported sports feeds loaded · 1' in app.caption[-1].value
    assert all(token not in x.value for x in app.text_input)
    app.selectbox[0].select('Español').run()
    assert not app.exception
    assert 'Fuentes deportivas compatibles · 1' in app.caption[-1].value


def test_scanner_empty_or_failed_catalog_keeps_scan_disabled(scanner):
    app, catalog = scanner
    token = 'SYNTHETIC_ONLY_123456789'
    app.secrets['ODDS_API_KEY'] = token
    catalog.return_value = []
    app.run()
    assert not app.exception and app.warning and not app.button
    catalog.side_effect = ValueError(token)
    app.run()
    assert not app.exception and app.error and not app.button
    assert token not in app.error[0].value
