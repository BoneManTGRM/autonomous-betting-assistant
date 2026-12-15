"""Subscriber exports must identify exactly what is priced and what remains unknown."""

import csv
from datetime import datetime, timedelta, timezone
from io import StringIO

import pytest

from autonomous_betting_agent import subscriber_export_center as exports
from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_report as reports
from autonomous_betting_agent.parlay_engine import ticket_key
from tests.test_ticket_profiles import snapshot


def package(data, es):
    report = exports.build_subscriber_export_center("demo", data)
    rows = exports.subscriber_package(report, "one")["client_safe_rows"]
    lang = "es-MX" if es else "en"
    return next(row for row in rows if row["market_type"] == "parlay"), (
        exports.export_subscriber_html(report, "one", lang),
        exports.export_subscriber_text(report, "one", lang),
        reports.recipient_csv(rows, es),
    )


@pytest.mark.parametrize("es", [False, True])
@pytest.mark.parametrize("exact,bound", [(True, False), (False, True), (False, False)])
def test_research_explains_each_missing_input_in_every_format(es, exact, bound):
    row, outputs = package(snapshot(exact=exact, bound=bound), es)
    quote = ("Cuota exacta manual" if es else "Exact manual quote") if exact else (
        "Cuota estimada" if es else "Estimated price")
    for body in outputs:
        for term in (
            "SIN APUESTA" if es else "NO BET", "Monto 0" if es else "Stake 0", quote, "Local", "Liga",
            "1. East vs West", "2. North vs South", "36.00%", "2.7778", "+3.60%", "+20.00%",
            "26.32%" if exact else "25.00%", "+36.80%" if exact else "+44.00%",
            row["price_timestamp"], row["expires_at_utc"], "Sin esa selección" if es else "Without that leg",
            "independencia" if es else "independence",
        ):
            assert term in body
        assert (("cuota exacta vigente" if es else "current exact ticket quote") in body) == (not exact)
        assert (("modelo conjunto validado" if es else "validated joint model") in body) == (not bound)
        if bound:
            assert "32.0%" in body and "+28.00%" in body
        else:
            assert ("VE conservador no disponibles" if es else "conservative EV unavailable") in body
        assert not any(key in body for key in ("ticket_seal", "ticket_profile", "validation_id", "fixture"))
    record, = csv.DictReader(StringIO(outputs[-1]))
    assert record["Monto" if es else "Stake"] == "0"


def five_legs():
    now = datetime.now(timezone.utc)
    legs = [
        dict(event_id=str(i), event=f"Club {i} {'A' * 80} vs Visitante {i}", sport="soccer", league="Liga",
             sportsbook="Local", market_type="total", selection="Over", line=i + .5, decimal_odds=2.0,
             model_probability=.6, sports_analysis_supported=True, source_mode="manual_verified",
             verification_method="manual", manual_attestation=True, price_timestamp=now.isoformat(),
             event_start_utc=(now + timedelta(hours=i)).isoformat())
        for i in range(1, 6)
    ]
    key = ticket_key(legs)
    ticket = dict(ticket_id=key, sportsbook="Local", decimal_odds=30, captured_at_utc=now.isoformat(),
                  source_mode="manual_verified", manual_attestation=True)
    joint = dict(ticket_id=key, validated=True, method="independent", validation_id="fixture",
                 model_version="test", modeled_at_utc=now.isoformat(), probability=.6**5, probability_lower=.07)
    profile = dict(subscriber_id="one", bankroll=500, sportsbooks="Local", risk_level="aggressive",
                   parlay_preference="parlay")
    return signals.build_subscriber_intelligence("demo", [profile], market_rows=legs, tickets=[ticket], joints=[joint])


@pytest.mark.parametrize("es", [False, True])
def test_all_five_lines_remain_readable_and_separate_in_actionable_exports(es):
    row, (html, text, table) = package(five_legs(), es)
    assert row["personal_action"] == "BET"
    assert html.count('<p class="leg">') == 5
    assert "overflow-wrap:anywhere" in html and "break-inside:avoid" in html
    for body in html, text, table:
        for i in range(1, 6):
            assert f"Club {i} {'A' * 80}" in body and f"Over · {i}.5 @ 2" in body
        assert body.count("Observada " if es else "Observed ") == 5
        assert body.count("Vence " if es else "Expires ") >= 5
        assert ("Cuota estimada 16" if es else "Estimated odds 16") in body
        assert ("Selección más débil" if es else "Weakest leg") in body
        assert "+110.00%" in body
    record, = csv.DictReader(StringIO(table))
    assert float(record["VE conservador" if es else "Conservative EV"]) == pytest.approx(.07 * 30 - 1)
    assert float(record["Cambio de VE por +0.10" if es else "EV change per +0.10"]) == pytest.approx(.6**5 * .1)


@pytest.mark.parametrize("exact", [False, True])
def test_expired_ticket_removed_from_all_exports(monkeypatch, exact):
    row, _ = package(snapshot(exact=exact), False)

    class Expired(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(row["expires_at_utc"])

    monkeypatch.setattr(reports, "datetime", Expired)
    for body in (reports.render_text("one", "one", row["price_timestamp"], [row], False),
                 reports.render_html("one", "one", row["price_timestamp"], [row], False), reports.recipient_csv([row], False)):
        assert "NO BET" in body and "Expired quote" in body
        assert "East" not in body and "North" not in body


def test_export_stops_research_when_the_model_expires_before_its_legs(monkeypatch):
    build = signals.build_subscriber_intelligence
    old_time = datetime.now(timezone.utc) - timedelta(minutes=13)

    def older_model(*args, **kwargs):
        kwargs["joints"][0]["modeled_at_utc"] = old_time.isoformat()
        return build(*args, **kwargs)

    monkeypatch.setattr(signals, "build_subscriber_intelligence", older_model)
    row, outputs = package(snapshot(exact=False), False)
    expiry = (old_time + reports.MAX_AGE).isoformat()
    assert row["expires_at_utc"] == expiry
    assert all(expiry in body for body in outputs)


@pytest.mark.parametrize("override", [
    {"reviewed_ticket": False}, {"estimated_price": True},
    {"ticket_probability_lower": None}, {"conservative_ev": 0},
])
def test_unreviewed_or_incomplete_public_ticket_cannot_render_a_bet(override):
    row, _ = package(snapshot(), False)
    rows = [dict(row, **override)]
    assert not reports.current_picks(rows)
    csv_body = reports.recipient_csv(rows, False)
    assert "NO BET" in csv_body and "East" not in csv_body
