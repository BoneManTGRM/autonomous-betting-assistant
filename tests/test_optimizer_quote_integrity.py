"""Pre-event quote integrity across ingestion, repricing and individual review."""
from datetime import datetime, timedelta, timezone

import pytest

from autonomous_betting_agent import market_optimizer_preview as optimizer
from autonomous_betting_agent import subscriber_intelligence as subscribers


@pytest.fixture
def price():
    now = datetime.now(timezone.utc)
    return dict(
        event_id="evt", event="North vs South", sport="soccer", sportsbook="Book",
        market_type="moneyline", selection="North", decimal_odds=2.1,
        model_probability=0.61, sports_analysis_supported=True, source_mode="manual_verified",
        verification_method="manual", manual_attestation=True,
        price_timestamp=(now - timedelta(minutes=1)).isoformat(),
        event_start_utc=(now + timedelta(hours=1)).isoformat(),
    )


def _review(rows):
    report = optimizer.build_market_optimizer_preview_from_text("review", optimizer.csv_from_rows(rows))
    profile = {"subscriber_id": "s1", "sportsbooks": "Book", "bankroll": 100}
    preview = subscribers.build_subscriber_intelligence("review", [profile], optimizer_report=report)
    assert not preview["errors"]
    return report, preview["subscriber_reports"][0]


@pytest.mark.parametrize("update", [
    {"american_odds": "-220"},
    {"american_odds": "+110", "odds_american": "-110"},
    {"model_prob": "40%"},
    {"verified_price": "NaN"},
    {"calibrated_probability": "NaN"},
    {"calibrated_probability": "67%", "calibrated_prob": "42%"},
    {"operator_attestation": "false"},
    {"model_probability_source": "market consensus"},
    {"probability_source": "market-baseline-only"},
    {"event_status": "in_progress"},
    {"provider_match_status": "no_match"},
    {"agent_decision": "watch_only"},
    {"final_decision": "NO BET"},
    {"risk_label": "DO_NOT_USE"},
    {"result_status": "win"},
    {"result": "loss"},
    {"market_type": "total", "selection": "Under 3.5 or Over 4.5", "line": 3.5},
    {"market_type": "total", "selection": "O/U 3.5", "line": 3.5},
    {"market_type": "total", "selection": "Over 3,5"},
    {"market_type": "total", "selection": "Under 3/3.5"},
    {"market_type": "total", "selection": "North Over 3.5"},
    {"market_type": "spread", "selection": "North -1,5"},
    {"selection": "North - 1.5"},
    {"market_type": "spread", "selection": "North -1.5 or South +1.5"},
    {"market_type": "player_prop", "selection": "Over 1.5", "player": "Ana",
     "prop_name": "Shots", "stat_type": "Goals"},
    {"team": "South"},
])
def test_ambiguous_or_restricted_quote_cannot_be_promoted(price, update):
    report, review = _review([{**price, "final_action": "BET", **update}])
    assert report["playable_count"] == review["bet_count"] == 0
    assert not report["marco_mode"]["best_plays"]
    assert report["market_hunter_rows"][0]["suggested_stake_units"] == 0
    assert review["recommendations"][0]["recommended_stake"] == 0


def test_equivalent_aliases_survive_individual_review(price):
    report, review = _review([dict(
        price, american_odds="+110", model_prob="61%", calibrated_probability="58%",
        calibrated_prob=0.58, operator_attestation="yes", team="North", result_status="pending",
    )])
    assert report["playable_count"] == review["bet_count"] == 1


def test_stricter_risk_alias_limits_subscriber_access(price):
    report, review = _review([dict(price, risk_level="LOW", risk_label="HIGH")])
    assert report["market_hunter_rows"][0]["risk_level"] == "HIGH"
    assert review["bet_count"] == 0


@pytest.mark.parametrize("update", [
    {"team": "North"},
    {"selection": "Moneyline: North"},
    {"selection": "Ganador: North"},
    {"duplicate_quote": True},
    {"price_timestamp": "unknown"},
])
def test_older_price_never_survives_an_unresolved_or_worse_update(price, update):
    new = {**price, "price_timestamp": datetime.now(timezone.utc).isoformat(), "decimal_odds": 1.2, **update}
    for rows in ([price, new], [new, price]):
        report, review = _review(rows)
        assert report["playable_count"] == review["bet_count"] == 0
        assert not report["best_book_rows"]


def test_same_timestamp_with_different_expiries_is_order_independent(price):
    shorter = dict(price, expires_at_utc=(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat())
    for rows in ([price, shorter], [shorter, price]):
        report, review = _review(rows)
        assert report["playable_count"] == review["bet_count"] == 0


def test_repeated_equivalent_observations_remain_one_quote_after_handoff(price):
    report, review = _review([price, dict(price, team="North", selection="Moneyline: North")])
    assert report["playable_count"] == review["bet_count"] == 1
    assert len(report["best_book_rows"]) == 1


@pytest.mark.parametrize("invalid", [
    "selection,selection\nNorth,South",
    "selection, SELECTION \nNorth,South",
    "event_id,selection\ne1,North,South",
    "event_id,selection\ne1",
    'event_id,selection\ne1,"North',
])
def test_direct_csv_entry_rejects_ambiguous_rows(invalid):
    with pytest.raises(ValueError):
        optimizer.build_market_optimizer_preview_from_text("review", invalid)


@pytest.mark.parametrize("limit", ["MAX_UPLOAD_BYTES", "MAX_CSV_ROWS", "MAX_CSV_COLUMNS"])
def test_csv_limits_apply_to_market_and_history_inputs(monkeypatch, limit):
    monkeypatch.setattr(optimizer, limit, 1)
    with pytest.raises(ValueError):
        optimizer.parse_csv_text("id,result\n1,win\n2,loss\n")


def test_segment_index_handles_missing_history_dimensions_once_per_segment(price, monkeypatch):
    quotes = [
        dict(price, event_id="a", league="East"),
        dict(price, event_id="b", league="east"),
        dict(price, event_id="c"),
        dict(price, event_id="d", sportsbook="Other"),
        dict(price, event_id="e", sportsbook=""),
    ]
    history = [
        dict(sport="Soccer", bookmaker="book", market="h2h", league="East", result="loss", profit_units="-1")
        for _ in range(5)
    ] + [
        dict(sport="soccer", sportsbook="Book", market_type="moneyline", result="win", profit_units="6"),
        dict(sport="soccer", sportsbook="Other", market_type="moneyline", result="win"),
        dict(sport="tennis", sportsbook="Book", market_type="moneyline", result="win"),
    ]
    expected = [optimizer.score_market_row(row, history) for row in quotes]
    calls = []
    original = optimizer._segment_statistics

    def track(rows):
        calls.append(len(rows))
        return original(rows)

    monkeypatch.setattr(optimizer, "_segment_statistics", track)
    report = optimizer.build_market_optimizer_preview("review", quotes, history)
    assert sorted(calls) == [1, 5, 6, 7]
    actual = {row["event_id"]: row for row in report["market_hunter_rows"]}
    for row in expected:
        for key in ("final_action", "segment_sample_size", "segment_risk_score", "segment_risk_reasons"):
            assert actual[row["event_id"]][key] == row[key]
    assert actual["a"]["segment_risk_score"] == 0.45
    assert actual["a"]["final_action"] == optimizer.NO_PLAY
    assert actual["c"]["segment_risk_score"] == 0.25
    assert actual["c"]["final_action"] == optimizer.PLAYABLE_VALUE
