"""Compare the recipient's offline HTML and TXT against the checked offer."""
from datetime import datetime, timedelta, timezone
from html import unescape
import re

import pytest

from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_export_center as exports
from autonomous_betting_agent import subscriber_report as reports


def _offer(**fields):
    now = datetime.now(timezone.utc)
    return dict({
        "event": "Alphas vs Eagles", "event_id": "match01", "sport": "basketball", "sportsbook": "Northside",
        "market_type": "moneyline", "selection": "Alphas", "decimal_odds": 2.1, "model_probability": .63,
        "calibrated_probability": .59, "sports_analysis_supported": True, "source_mode": "manual_verified",
        "manual_attestation": True, "verification_method": "manual", "price_timestamp": now.isoformat(),
        "event_start_utc": (now + timedelta(days=1)).isoformat(),
    }, **fields)


def _report(*rows):
    profile = dict(subscriber_id="one", name="Ana C.", bankroll=10000, sportsbooks="Northside", max_stake_per_bet=123.456789)
    preview = signals.build_subscriber_intelligence("session", [profile], market_rows=rows)
    return exports.build_subscriber_export_center("session", preview)


def _both(report, lang="en"):
    markup = exports.export_subscriber_html(report, "one", lang)
    return unescape(re.sub("<[^>]*>", "", markup)), exports.export_subscriber_text(report, "one", lang)


@pytest.mark.parametrize("terms,expected", [
    (dict(selection="Ganador: Alphas", team="Alphas"), "Moneyline · Alphas"),
    (dict(market_type="spread", selection="Point Spread: Alphas −1.5", team="Alphas", line=-1.5), "Spread · Alphas · -1.5"),
    (dict(market_type="spread", selection="Alphas", line=1.5), "Spread · Alphas · +1.5"),
    (dict(market_type="spread", selection="Alphas (-1.5)", line=-1.5), "Spread · Alphas · -1.5"),
    (dict(market_type="run_line", selection="Eagles +2.5", line=2.5), "Run line · Eagles · +2.5"),
    (dict(market_type="team_total", selection="Alphas Over 2.5", line=2.5, team="Alphas"), "Team total · Alphas · Over · 2.5"),
    (dict(market_type="total", selection="Game Total: Under 154.5"), "Game total · Under · 154.5"),
    (dict(market_type="player_prop", selection="Zoe Over 3.5 Shots", player="Zoe", prop_name="Shots", line=3.5),
     "Player prop · Zoe · Shots · Over · 3.5"),
    (dict(market_type="player_prop", selection="Zoe O3.5 Shots", team="Alphas", player="Zoe", prop_name="Shots", line=3.5),
     "Player prop · Alphas · Zoe · Shots · Over · 3.5"),
])
def test_line_participant_and_market_appear_once_in_each_contract(terms, expected):
    for output in _both(_report(_offer(**terms))):
        assert expected in output.splitlines()


@pytest.mark.parametrize("lang,labels", [
    ("en", ["Original model", "Adjusted estimate", "Implied probability", "Expected value", "Manual quote"]),
    ("es", ["Modelo original", "Estimación ajustada", "Prob. implícita", "Valor esperado", "Cuota manual"]),
])
def test_discloses_probability_used_and_precision_without_inventing_validation(lang, labels):
    report = _report(_offer())
    for output in _both(report, lang):
        for item in [*labels, "63.0%", "59.0%", "47.6%", "+11.4 pp", "+23.9%", "123.456789", "1.779662"]:
            assert item in output
        assert "123.457" not in output and "calibrat" not in output.lower()
    for output in _both(_report(_offer(calibrated_probability=None)), lang):
        assert labels[1] not in output and "63.0%" in output and "+32.3%" in output


def test_expiry_and_exclusion_counts_do_not_reveal_hidden_terms(monkeypatch):
    first = _offer()
    second = _offer(event="Private fixture", event_id="hidden", sportsbook="Partner A")
    report = _report(first, second)
    for output in _both(report):
        assert "Northside" in output and "Profile filters" in output
        assert "Private fixture" not in output and "Partner A" not in output
    future = datetime.now(timezone.utc) + timedelta(minutes=16)

    class Expired(datetime):
        @classmethod
        def now(cls, tz=None):
            return future.astimezone(tz)

    monkeypatch.setattr(reports, "datetime", Expired)
    for lang, labels in (("en", ("NO BET", "Expired quote", "Profile filters")),
                         ("es", ("SIN APUESTA", "Cuota vencida", "Filtros del perfil"))):
        for output in _both(report, lang):
            assert all(item in output for item in labels)
            assert not any(item in output for item in ("Alphas", "Northside", "Private fixture", "Partner A", "123.456789"))


def test_published_selection_ids_and_filter_messages_do_not_become_html():
    report = _report(_offer(market_type='total', selection='Over 2.5', line=2.5, event='North & East <24>'))
    markup = exports.export_subscriber_html(report, "one", "es-MX")
    assert 'lang="es-MX"' in markup and 'North &amp; East &lt;24&gt;' in markup
    assert "Más de" in markup and "Over · 2.5" in markup
    assert 'match01' not in markup


def test_probability_rounding_does_not_imply_certainty():
    for output in _both(_report(_offer(model_probability=.99999))):
        assert ">99.9%" in output and "100.0%" not in output


def test_minimum_price_and_verification_failures_use_fixed_recipient_labels():
    report = _report(
        _offer(event="Price constrained", minimum_playable_odds=2.2),
        _offer(event="Unsupported method", event_id="match02", model_probability_source="market_baseline"),
    )
    for output in _both(report):
        assert "NO BET" in output
        assert "Price below the required minimum" in output and "Missing independent estimate" in output
        assert "Price constrained" not in output and "Unsupported method" not in output


def test_blocked_metadata_is_not_exposed_even_when_missing_or_unrecognized():
    rows = [dict(personal_action=signals.WAIT, filter_reason=None, why_not=None),
            dict(personal_action=signals.NO_BET, filter_reason="private diagnostic")]
    for render in (reports.render_html, reports.render_text):
        body = render("A", "one", datetime.now(timezone.utc).isoformat(), rows, False)
        assert "NO BET" in body and "private diagnostic" not in body
