"""Quote arithmetic and consistency across ranking and history inputs."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING

import pytest

from autonomous_betting_agent import market_optimizer_preview as optimizer
from autonomous_betting_agent import subscriber_intelligence as subscribers


@pytest.fixture
def offer():
    now = datetime.now(timezone.utc)
    return dict(
        event_id="one", event="North vs South", sport="soccer", sportsbook="A",
        market_type="moneyline", selection="North", decimal_odds=2.0,
        model_probability=0.625, sports_analysis_supported=True, source_mode="manual_verified",
        verification_method="manual", manual_attestation=True,
        price_timestamp=(now - timedelta(minutes=1)).isoformat(),
        event_start_utc=(now + timedelta(hours=1)).isoformat(),
    )


@pytest.mark.parametrize("estimate, price", [
    (0.5376, 1.953125), ("60%", 1.75), (0.625, 1.68), (0.70, 1.50), (0.75, 1.4),
])
def test_exact_return_boundary_matches_decision_and_display(offer, estimate, price):
    at = optimizer.score_market_row(dict(offer, model_probability=estimate, decimal_odds=price))
    assert at["minimum_playable_odds"] == price
    assert at["ev"] == 0.05
    assert at["final_action"] == optimizer.PLAYABLE_VALUE
    below = optimizer.score_market_row(dict(offer, model_probability=estimate, decimal_odds=price - 0.0000001))
    assert below["final_action"] != optimizer.PLAYABLE_VALUE
    assert below["suggested_stake_fraction"] == 0


def test_price_threshold_rounds_up_to_the_next_available_increment():
    for bp in range(300, 10_000):
        prob = Decimal(bp) / 10_000
        target = max(1 / (prob - Decimal("0.02")), Decimal("1.05") / prob)
        expected = target.quantize(Decimal("0.000001"), rounding=ROUND_CEILING)
        assert optimizer.min_playable_odds(float(prob)) == float(expected)


@pytest.mark.parametrize("fields", [
    {"price": 1.2}, {"best_price": "NaN"}, {"decimal_odds": "2_0"},
    {"game_id": "two"}, {"match_id": "two"}, {"site": "B"}, {"type": "handicap"},
    {"market": "invalid"}, {"report_source_mode": "saved"}, {"price_verification_method": "automated"},
    {"captured_at_utc": "2020-01-01T00:00:00Z"}, {"minimum_playable_odds": "NaN"},
    {"market_type": "total", "selection": "Over 3.5", "line": 3.5, "team": "North"},
    {"selection": "Home", "selected_pick": "Away"}, {"selection": "North", "selected_pick": "Away"},
    {"market_type": "total", "selection": "Over 3.5", "selected_pick": "North Over 3.5"},
    {"market_type": "team_total", "selection": "Over 3.5", "team": "North", "selected_pick": "South Over 3.5"},
    {"segment_risk_score": 0.4}, {"segment_risk_score": "NaN"},
])
def test_conflicting_or_malformed_quote_never_reaches_rankings(offer, fields):
    report = optimizer.build_market_optimizer_preview("quotes", [dict(offer, **fields)])
    assert report["no_play_count"] == 1
    assert report["best_single"] is None
    assert report["best_book_rows"] == []
    assert report["market_hunter_rows"][0]["suggested_stake_units"] == 0


def test_consistent_aliases_and_percentage_are_accepted(offer):
    scored = optimizer.score_market_row(dict(
        offer, price="2", best_price="2.00", site="a", type="h2h", game_id="one", match_id="one",
        price_verification_method="operator", report_source_mode="manually_verified",
        captured_at_utc=offer["price_timestamp"], model_prob="62.5%", american_odds="+100",
    ))
    assert scored["final_action"] == optimizer.PLAYABLE_VALUE


def test_top_quotes_and_chain_use_unrounded_ev_independent_of_input_order(offer):
    better = dict(offer, sportsbook="B", decimal_odds=2.0000004)
    other = dict(offer, event_id="two", event="East vs West", selection="East", decimal_odds=1.9)
    for rows in ([offer, better, other], [other, better, offer]):
        report = optimizer.build_market_optimizer_preview("quotes", rows)
        assert report["best_book_rows"][0]["best_sportsbook"] == "B"
        assert report["best_single"]["sportsbook"] == "B"
        assert report["chain_builder_rows"][0]["sportsbooks"] == ["B", "A"]


def test_history_uses_net_units_and_resolved_grades_separately_from_roi():
    history = [
        {"result_status": "lost", "profit_loss": -10, "roi": "-100%"},
        {"result_status": "won", "profit_units": 3, "roi": "300%"},
        {"result_status": "pending", "profit_units": 20},
        {"result": "win", "result_status": "loss", "profit_units": 20},
        {"result": "win", "report_accounting_quarantined": True, "profit_units": 20},
    ]
    segment = optimizer.historical_segment_risk({}, history)
    assert segment["sample_size"] == 2
    assert segment["win_rate"] == 0.5
    assert segment["profit_sum"] == -7
    assert segment["segment_risk_reasons"] == ["negative historical return"]


def test_roi_only_history_is_a_risk_signal_without_fabricating_units():
    segment = optimizer.historical_segment_risk({}, [{"result": "loss", "roi": "-50%"}])
    assert segment["profit_sum"] is None
    assert segment["segment_risk_reasons"] == ["negative historical return"]


def test_percentage_and_fraction_do_not_create_a_false_cross_book_conflict(offer):
    first = dict(offer, model_probability="52.06%", decimal_odds=2.1)
    second = dict(offer, model_probability=0.5206, sportsbook="B", decimal_odds=2.2)
    report = optimizer.build_market_optimizer_preview("quotes", [first, second])
    assert report["playable_count"] == 2
    assert report["best_single"]["sportsbook"] == "B"


def test_history_risk_survives_optimizer_to_subscriber_revalidation(offer):
    history = [dict(sport="soccer", market="h2h", sportsbook="A", result_status="loss", profit_units=-1)]
    report = optimizer.build_market_optimizer_preview("quotes", [offer], history)
    first = report["best_single"]
    assert first["segment_risk_score"] == 0.2 and first["segment_sample_size"] == 1
    replay = optimizer.score_market_row(first)
    for key in ("segment_risk_score", "segment_risk_reasons", "segment_sample_size",
                "market_quality_score", "risk_level", "why_fail"):
        assert replay[key] == first[key]
    profile = {"subscriber_id": "review", "sportsbooks": "A", "bankroll": 100}
    personalized = subscribers.build_subscriber_intelligence_from_text(
        "quotes", subscribers.csv_from_rows([profile]), optimizer.export_market_optimizer_json(report),
    )
    assert not personalized["errors"]
    row = personalized["subscriber_reports"][0]["recommendations"][0]
    assert row["personal_action"] == subscribers.BET
    assert row["segment_risk_score"] == 0.2
    assert not subscribers.validate_subscriber_pick(subscribers.normalize_profile(profile), row)
    assert not any(key.startswith("segment_") for key in report["marco_mode"]["best_plays"][0])


@pytest.mark.parametrize("alias", [{}, {"decimal_odds": 1.666667}, {"price": 1.666667}])
def test_unrounded_american_price_cannot_inflate_a_subthreshold_return(offer, alias):
    american = {**offer, "decimal_odds": None, "american_odds": -150, **alias}
    at = optimizer.score_market_row(dict(american, model_probability=0.63))
    assert at["final_action"] == optimizer.PLAYABLE_VALUE
    assert at["minimum_playable_odds"] <= at["decimal_odds"]
    below = optimizer.score_market_row(dict(american, model_probability=0.62999999))
    assert below["final_action"] != optimizer.PLAYABLE_VALUE
    assert below["minimum_playable_odds"] > below["decimal_odds"]


@pytest.mark.parametrize("selection", ["North-1.5", "North (-1.5)", "North -1.5"])
def test_equivalent_handicaps_are_checked_against_the_same_receipt(offer, selection):
    first = dict(offer, market_type="spread", selection=selection, line=-1.5)
    assert optimizer.score_market_row(first)["final_action"] == optimizer.PLAYABLE_VALUE
    assert optimizer.score_market_row(dict(first, line=1.5))["final_action"] == optimizer.NO_PLAY
    second = dict(first, selection="North", decimal_odds=1.2, price_timestamp=datetime.now(timezone.utc).isoformat())
    assert optimizer.build_market_optimizer_preview("quotes", [first, second])["best_single"] is None


def test_unsigned_fraction_does_not_confirm_a_signed_handicap(offer):
    quote = dict(offer, market_type="spread", selection="North 1.5", line=-1.5)
    assert optimizer.score_market_row(quote)["final_action"] == optimizer.NO_PLAY
