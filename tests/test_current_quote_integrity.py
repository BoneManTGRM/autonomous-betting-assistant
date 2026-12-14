"""Offline regression fixtures. All prices and identities are synthetic."""
from datetime import datetime, timedelta, timezone
from itertools import permutations
import traceback

import pytest
import requests

from autonomous_betting_agent import live_odds, market_optimizer_preview as opt
from autonomous_betting_agent import report_public_quality as public
from autonomous_betting_agent import report_verification_gate as gate

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def quote(**fields):
    return {
        "event": "Home vs Away", "sport": "baseball", "selection": "Home",
        "market_type": "moneyline", "sportsbook": "Book", "decimal_odds": 2.0,
        "event_id": "one", "provider_event_id": "one", "source_mode": "provider",
        "provider": "test feed", "provider_verified": True, "sports_analysis_supported": True,
        "price_timestamp": NOW.isoformat(), "event_start_utc": (NOW + timedelta(hours=1)).isoformat(),
        "model_probability": .6, **fields,
    }


@pytest.mark.parametrize("fields", [
    {"odds_provider": "different feed"}, {"price_verification_method": "manual"},
    {"calibrated_probability": "NaN"}, {"best_price": "NaN"},
    {"model_market_edge": .1, "ev": -.1, "expected_value_per_unit": .2},
    {"model_prob": ".45"}, {"calibrated_prob": ".8", "calibrated_probability": ".6"},
    {"calibrated_probability": ".7", "model_probability": ".45"},
    {"model_probability": "1%", "learned_model_probability": ".98", "confidence": "Strong"},
    {"model_probability": None, "model_probability_clean": ".9"},
    {"model_probability": ".51"}, {"decimal_odds": 1.74999999},
    {"minimum_playable_odds": 2.01}, {"segment_risk_score": .4},
    {"publish_ready": False}, {"report_lane": "research"}, {"consumer_action": "WATCH ONLY"},
    {"quote_matched": False}, {"is_stale": True}, {"stale_line": True}, {"market_status": "suspended"},
    {"odds_status": "unverified"}, {"quote_event_id": "another"}, {"site": "different"},
    {"market_type": "player_prop", "selection": "Over 2.5"},
    {"market_type": "total", "selection": "Over 2.5", "line": "2,5"},
    {"market_type": "total", "selection": "Over 2.5", "line": "2.5000000001"},
])
def test_same_rejection_across_report_and_optimizer(fields):
    row = quote(**fields)
    assert gate.classify_report_row(row, NOW)["report_verification_class"] != gate.VERIFIED_BUYER_PICK
    assert opt.score_market_row(row, now=NOW)["final_action"] != opt.PLAYABLE_VALUE


def test_percentage_points_stay_on_the_same_scale_in_public_reports():
    for p in (0.1, 0.99, 1, 1.001, 50, 99.9):
        assert public.probability(f"{p}%") == pytest.approx(p / 100)
    classified = gate.classify_report_row(quote(model_probability="1%", learned_model_probability=".98"), NOW)
    assert classified["model_probability"] == .01
    assert classified["expected_value_per_unit"] == -.98


def test_no_rounding_down_the_threshold_and_quote_expires_at_first_boundary():
    row = quote(decimal_odds=1.75, model_probability="60%", calibrated_probability=".60")
    card = gate.classify_report_row(row, NOW)
    scored = opt.score_market_row(row, now=NOW)
    assert card["report_verification_class"] == gate.VERIFIED_BUYER_PICK
    assert card["expires_at_utc"] == scored["expires_at_utc"]
    assert card["minimum_playable_odds"] == scored["minimum_playable_odds"] == 1.75
    assert card["expected_value_per_unit"] == scored["ev"] == .05


@pytest.mark.parametrize("changed", [
    {"decimal_odds": 1.2}, {"provider_verified": False}, {"market_status": "suspended"},
    {"price_timestamp": "unknown"}, {"price_timestamp": NOW.isoformat(), "decimal_odds": 2.1},
])
def test_replaced_or_conflicting_offer_cannot_win_a_report_slot(changed):
    newer = quote(**{"price_timestamp": (NOW + timedelta(seconds=1)).isoformat(), **changed})
    for rows in permutations((quote(), newer)):
        picks = gate.build_verified_100_report_rows(rows, now=NOW + timedelta(seconds=2))
        assert picks[0]["report_verification_class"] == gate.NO_VERIFIED_CLASS


def test_report_replacement_compares_the_same_contract_not_nearby_lines():
    old = quote(market_type="spread", selection="Home -1.5")
    newer = quote(market_type="spread", line=-1.5, decimal_odds=1.3, price_timestamp=(NOW + timedelta(seconds=1)).isoformat())
    other = quote(market_type="spread", line=-2.5, decimal_odds=1.9)
    for rows in permutations((old, newer, other)):
        picks = gate.build_verified_100_report_rows(rows, now=NOW + timedelta(seconds=2))
        assert [row["verified_price"] for row in picks] == [1.9]


def book(key, home_price, observed=None):
    return {"key": key, "markets": [{"key": "h2h", "outcomes": [
        {"name": "Home", "price": home_price}, {"name": "Away", "price": 2.0},
    ], **({"last_update": observed} if observed else {})}]}


def test_scan_uses_only_current_timestamped_books_and_unmodified_consensus(monkeypatch):
    event = {
        "id": "fixture", "sport_key": "test", "home_team": "Home", "away_team": "Away",
        "commence_time": (NOW + timedelta(hours=1)).isoformat(),
        "bookmakers": [
            book("A", 2.2, (NOW - timedelta(minutes=2)).isoformat()), book("B", 2.0, NOW.isoformat()),
            book("Missing", 5.0), book("Malformed", 8.0, "now"),
            book("Too old", 6.0, (NOW - timedelta(minutes=15)).isoformat()),
            book("Future", 7.0, (NOW + timedelta(seconds=1)).isoformat()),
        ],
    }
    monkeypatch.setattr(live_odds, "fetch_odds", lambda *a, **kw: [event])
    summary, = live_odds.scan_market("fixture", "test", now=NOW)
    home = next(o for o in summary.outcomes if o.name == "Home")
    assert home.source_count == 2 and home.best_price == 2.2 and home.best_bookmaker == "A"
    assert home.price_timestamp == (NOW - timedelta(minutes=2)).isoformat()
    assert home.baseline_timestamp == NOW.isoformat()
    assert home.normalized_probability == pytest.approx((2 / 4.2 + .5) / 2)
    assert not live_odds.scan_market("fixture", "test", now=NOW + timedelta(hours=1))


def test_provider_http_error_does_not_expose_key(monkeypatch):
    key = "not-a-real-token-1234567890"

    def fail(*args, **kwargs):
        raise requests.Timeout("timeout at request?apiKey=" + key)

    monkeypatch.setattr(live_odds.requests, "get", fail)
    with pytest.raises(RuntimeError):
        try:
            live_odds.fetch_odds(key, "test")
        except Exception as exc:
            assert key not in traceback.format_exc()
            assert isinstance(exc, RuntimeError)
            raise


def test_dashboard_and_optimizer_research_are_parlays_not_sequential_chains():
    from autonomous_betting_agent import market_dashboard_bridge as bridge, parlay_engine as math
    from autonomous_betting_agent import pro_recommendation_cards as cards
    rows = [quote(), quote(event="East vs West", selection="West", event_id="two", provider_event_id="two")]
    scored = [opt.score_market_row(r, now=NOW) for r in rows]
    comparison, = opt.chain_preview(scored, now=NOW)
    direct = math.analyze_parlay(scored, now=NOW)
    assert comparison["decision_version"] == direct["version"]
    assert comparison["combined_probability"] == direct["confidence"] == .36
    assert comparison["combined_ev"] == direct["estimated_ev"]
    assert comparison["status"] == direct["status"] == "RESEARCH"
    assert not comparison["actionable"]
    assert bridge.build_tracking_rows("test", [], [comparison])[0]["single_vs_chain"] == "parlay"
    assert cards.best_chain_pairing(rows[0], [comparison]) == "None"


def test_chain_pairing_must_match_event_and_selection_at_same_index():
    from autonomous_betting_agent import pro_recommendation_cards as cards
    old = dict(events=["one-more", "one"], selections=["Home", "Away"],
               final_action="CHAIN PREVIEW", chain_id="other")
    assert cards.best_chain_pairing(quote(), [old]) == "None"


def test_source_price_replacement_survives_export():
    from autonomous_betting_agent.report_export_service import verified_report_cards
    now = datetime.now(timezone.utc)
    a = quote(price_timestamp=(now - timedelta(minutes=1)).isoformat(),
              event_start_utc=(now + timedelta(hours=1)).isoformat())
    b = dict(a, decimal_odds=1.2, price_timestamp=now.isoformat())
    for rows in permutations([a, b]):
        cards = verified_report_cards(rows)
        assert gate.VERIFIED_BUYER_PICK not in cards["report_verification_class"].tolist()


def test_experimental_calibration_never_overwrites_unmodified_market():
    event = {
        "id": "fixture", "sport_key": "test", "home_team": "Home", "away_team": "Away",
        "commence_time": (NOW + timedelta(hours=1)).isoformat(),
        "bookmakers": [book("A", 1.5, NOW.isoformat())],
    }
    summary = live_odds.summarize_event(event, now=NOW)
    from types import SimpleNamespace
    shadow = live_odds._apply_calibration(summary, SimpleNamespace(apply=lambda p: 1 - p))
    assert shadow.favorite_probability == summary.favorite_probability
    for old, new in zip(summary.outcomes, shadow.outcomes):
        assert new.normalized_probability == old.normalized_probability
        assert new.shadow_probability == pytest.approx(1 - old.normalized_probability)


def test_period_specific_price_cannot_be_replayed_as_a_full_game_quote():
    period = quote(market_period="first_half")
    assert gate.classify_report_row(period, NOW)["report_verification_class"] != gate.VERIFIED_BUYER_PICK
    assert opt.score_market_row(period, now=NOW)["final_action"] == opt.NO_PLAY


def test_structured_optimizer_recommendations_expire_in_saved_previews():
    from autonomous_betting_agent import market_dashboard_bridge as bridge
    from autonomous_betting_agent import pro_recommendation_cards as cards
    old = datetime.now(timezone.utc) - timedelta(minutes=20)
    row = quote(price_timestamp=old.isoformat(), event_start_utc=(old + timedelta(hours=2)).isoformat())
    scored = opt.score_market_row(row, now=old)
    assert scored["final_action"] == opt.PLAYABLE_VALUE
    dashboard = bridge.build_market_dashboard_bridge(market_rows=[scored])
    assert not dashboard["dashboard_cards"]["playable_count"]
    preview = cards.build_pro_recommendation_cards(market_rows=[scored])
    assert preview["bet_count"] == 0
    assert preview["recommendation_cards"][0]["suggested_stake"] == 0


def test_duplicate_provider_fixture_evidence_not_counted_twice(monkeypatch):
    event = {
        "id": "fixture", "sport_key": "test", "home_team": "Home", "away_team": "Away",
        "commence_time": (NOW + timedelta(hours=1)).isoformat(),
        "bookmakers": [book("A", 1.5, NOW.isoformat())],
    }
    payload = [event, event.copy()]
    monkeypatch.setattr(live_odds, "fetch_odds", lambda *a, **kw: payload)
    assert len(live_odds.scan_market("fixture", "test", now=NOW)) == 1
    payload.append(dict(event, away_team="Wrong participant"))
    assert live_odds.scan_market("fixture", "test", now=NOW) == []


@pytest.mark.parametrize("language", ["English", "Español"])
def test_scanner_renders_actual_market_and_does_not_retry_price_calls(monkeypatch, language):
    from streamlit.testing.v1 import AppTest
    from unittest.mock import Mock

    catalog = [live_odds.SportInfo("test", "Test", "Test", "", True, False)]
    event = live_odds.summarize_event({
        "id": "fixture", "sport_key": "test", "home_team": "Home", "away_team": "Away",
        "commence_time": "2099-01-01T12:00:00Z",
        "bookmakers": [book("A", 1.5, NOW.isoformat()), book("B", 1.6, NOW.isoformat())],
    })
    scan = Mock(return_value=[event])
    monkeypatch.setattr(live_odds, "list_sports", lambda *args, **kw: catalog)
    monkeypatch.setattr(live_odds, "scan_market", scan)
    app = AppTest.from_file("../pages/live_scanner.py")
    app.secrets["ODDS_API_KEY"] = "synthetic_for_tests_only"
    app.run(timeout=30)
    app.selectbox[0].select(language).run(timeout=30)
    assert not app.exception
    app.button[0].click().run(timeout=30)
    assert not app.exception
    assert NOW.isoformat() in app.dataframe[0].value.to_string()
    assert app.dataframe[0].value.shape[0] == 2
    scan.assert_called_once()
    scan.reset_mock()
    scan.return_value = []
    app.button[0].click().run(timeout=30)
    assert not app.exception
    scan.assert_called_once()
