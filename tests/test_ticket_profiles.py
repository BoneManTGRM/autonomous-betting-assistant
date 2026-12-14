from datetime import datetime, timedelta, timezone
import pytest

from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_export_center as exports
from autonomous_betting_agent.parlay_engine import ticket_key


def snapshot(*, exact=True, bound=True, **filters):
    now = datetime.now(timezone.utc)
    legs = [
        dict(event_id=str(i), event=team+" vs "+other, sport="soccer", league="Liga",
             sportsbook="Local", market_type="moneyline", selection=team,
             decimal_odds=2.0, model_probability=.6, sports_analysis_supported=True,
             source_mode="manual_verified", verification_method="manual", manual_attestation=True,
             price_timestamp=now.isoformat(), event_start_utc=(now+timedelta(hours=i+2)).isoformat())
        for i, (team, other) in enumerate([("North", "South"), ("East", "West")])
    ]
    key = ticket_key(legs)
    ticket = dict(ticket_id=key, sportsbook="Local", decimal_odds=3.8, captured_at_utc=now.isoformat(),
                  source_mode="manual_verified", manual_attestation=True)
    joint = dict(ticket_id=key, validated=True, method="independent", validation_id="fixture",
                 model_version="test", modeled_at_utc=now.isoformat(), probability=.36, probability_lower=.32)
    profile = dict(subscriber_id="one", bankroll=500, sportsbooks="Local", risk_level="aggressive",
                   parlay_preference="parlay")
    other = dict(profile, subscriber_id="two", avoid_list="North")
    return signals.build_subscriber_intelligence("demo", [{**profile, **filters}, other], market_rows=legs,
                                                  tickets=[ticket] if exact else [], joints=[joint] if bound else [])


def test_ticket_profile_gets_verified_ticket_and_never_a_single():
    data = snapshot()
    first, other = data["subscriber_reports"]
    assert first["bet_count"] == 1 and other["bet_count"] == 0
    row = first["recommendations"][0]
    assert row["market_type"] == "parlay" and row["personal_action"] == "BET"
    assert row["ev"] == pytest.approx(.368) and row["recommended_stake"] > 0
    assert not signals.validate_subscriber_pick(data["profiles"][0], row)
    assert signals.validate_subscriber_pick(data["profiles"][0], dict(row, decimal_odds=4))
    report = exports.build_subscriber_export_center("demo", data)
    for render in exports.export_subscriber_html, exports.export_subscriber_text:
        result = render(report, "one", "es-MX")
        assert all(t in result for t in ["North", "East", "Ganador", "3.8", "36.8%", "más débil"])
        assert "North" not in render(report, "two", "es")


@pytest.mark.parametrize("opts", [{"exact":False}, {"bound":False}, {"risk_level":"balanced"},
                                  {"avoid_list":"East"}, {"max_daily_bets":0}])
def test_ticket_controls(opts):
    data = snapshot(**opts)
    assert not any(r["recommended_stake"] for r in data["personalized_rows"])
    report = exports.build_subscriber_export_center("demo", data)
    text = exports.export_subscriber_text(report, "one", "en")
    assert "NO BET" in text
    if "exact" in opts or "bound" in opts:
        assert "Research only" in text and "North" in text and "East" in text


@pytest.mark.parametrize("es", [True, False])
def test_recipient_csv_isolates_research_and_blocked_contracts(es):
    from autonomous_betting_agent.subscriber_report import recipient_csv
    report = exports.build_subscriber_export_center("demo", snapshot(exact=False))
    first = recipient_csv(exports.subscriber_package(report, "one")["client_safe_rows"], es)
    blocked = recipient_csv(exports.subscriber_package(report, "two")["client_safe_rows"], es)
    assert ("SIN APUESTA" if es else "NO BET") in first and "36.00%" in first
    assert ("Ganador" if es else "Moneyline") in first
    assert "North" in first and "North" not in blocked and "East" not in blocked
    assert "ticket_seal" not in first and "ticket_profile" not in first
