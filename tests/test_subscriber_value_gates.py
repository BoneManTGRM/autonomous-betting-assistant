"""End-to-end checks using local synthetic observations, with no provider calls."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from autonomous_betting_agent import market_optimizer_preview as opt
from autonomous_betting_agent import subscriber_intelligence as sub


@pytest.fixture
def quote():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    return {
        "event_id": "a", "event": "North vs South", "sport": "soccer", "league": "demo",
        "sportsbook": "Caliente", "market_type": "moneyline", "selection": "North",
        "decimal_odds": 2.0, "model_probability": 0.65, "sports_analysis_supported": True,
        "source_mode": "manual_verified", "verification_method": "manual", "manual_attestation": True,
        "price_timestamp": (now - timedelta(minutes=2)).isoformat(),
        "event_start_utc": (now + timedelta(hours=2)).isoformat(),
    }


def profile(**updates):
    return {"subscriber_id": "S1", "sportsbooks": "Caliente;Playdoit", "bankroll": 1000, **updates}


def preview(rows, *subscribers):
    source = opt.build_market_optimizer_preview("test", rows, bankroll=999999)
    report = sub.build_subscriber_intelligence_from_text(
        "test", sub.csv_from_rows(subscribers or [profile()]), opt.export_market_optimizer_json(source),
    )
    assert not report["errors"]
    return report["subscriber_reports"]


@pytest.mark.parametrize("change", [
    {"sports_analysis_supported": False}, {"sports_analysis_supported": ""},
    {"model_probability_source": "price_implied"}, {"probability_source": "market_baseline_only"},
    {"model_probability": "", "confidence": "90%"}, {"model_probability": "125%"},
    {"model_probability": 1.1}, {"calibrated_probability": float("inf")},
    {"model_probability": .45, "calibrated_probability": .8}, {"model_supported": False},
    {"sports_analysis_passed": "no"}, {"model_probability": 0.99, "decimal_odds": 1.001},
    {"decimal_odds": float("nan")}, {"decimal_odds": float("inf")}, {"decimal_odds": 1.0},
    {"decimal_odds": "2,0"}, {"verified_price": 1.1}, {"minimum_playable_odds": 2.5},
    {"manual_attestation": ""}, {"source_mode": "uploaded_row"}, {"verification_method": ""},
    {"is_demo": True}, {"odds_verified": False}, {"demo_data": True}, {"event_id": ""},
    {"price_timestamp": "now"}, {"price_timestamp": "2025-01-01T12:00:00Z"},
    {"price_timestamp": "2099-04-04T12:00:00Z"}, {"event_start_utc": ""},
    {"event_start_utc": "2099-03-02T00:00:00"}, {"event_start_utc": "2001-01-01T10:00:00Z"},
    {"stale_line": True}, {"market_status": "suspended"}, {"is_live": True},
    {"manual_event_id": "other"}, {"quote_selection": "South"}, {"verified_book": "Other"},
    {"market_type": "parlay"}, {"market_type": "spread", "line": ""},
    {"market_type": "spread", "selection": "North -1.5", "line": -2},
    {"market_type": "total", "selection": "Over", "line": "na"},
    {"market_type": "total", "selection": "Over 3", "line": 2.5},
    {"market_type": "player_prop", "selection": "Over 3", "line": 3},
    {"sportsbook": ""}, {"sport": ""}, {"selection": ""}, {"risk_level": "DO NOT USE"},
    {"market_type": "moneyline", "selection": "North -1.5"},
    {"market_type": "spread", "selection": "North", "line": "-1,5"},
    {"market_type": "team_total", "selection": "North Over 2.5", "line": 2.5, "team": "South"},
    {"market_type": "total", "selection": "Under", "line": -3},
    {"odds_timestamp": "2001-04-02T15:00:00Z"}, {"expires_at_utc": "2001-04-02T15:00:00Z"},
    {"source_action": "NO BET"}, {"personal_action": "WATCH"}, {"risk_class": "DO NOT USE"},
])
def test_imported_positive_label_never_bypasses_gates(quote, change):
    row = {**quote, "ev": .8, "edge": .4, "final_action": "BET", **change}
    scored = opt.score_market_row(row)
    assert scored["final_action"] != opt.PLAYABLE_VALUE
    assert scored["suggested_stake_fraction"] == 0
    assert not scored["chain_eligible"]
    personal = sub.personalize_row(sub.normalize_profile(profile()), row)
    assert personal["personal_action"] != sub.BET
    assert personal["recommended_stake"] == 0 and not personal["why"]


def test_attestation_expires_at_start_or_fifteen_minutes_and_cannot_be_refreshed_by_replay(quote):
    now = datetime.now(timezone.utc)
    quote.update(event_start_utc=(now + timedelta(seconds=30)).isoformat())
    first = opt.score_market_row(quote, now=now)
    assert first["expires_at_utc"] == quote["event_start_utc"]
    assert first["final_action"] == opt.PLAYABLE_VALUE
    assert opt.score_market_row(first, now=now + timedelta(seconds=30))["final_action"] == opt.NO_PLAY
    quote.update(event_start_utc=(now + timedelta(hours=1)).isoformat(), price_timestamp=now.isoformat())
    second = opt.score_market_row(quote, now=now)
    assert opt.score_market_row(second, now=now + timedelta(minutes=15))["final_action"] == opt.NO_PLAY


def test_provider_receipt_and_same_quote_manual_input_agree(quote):
    quote["model_probability"] = "65%"
    provider = dict(quote, source_mode="provider", verification_method="automated_provider",
                    provider="sample provider", provider_event_id="a", provider_verified=True, manual_attestation=False)
    for row in (quote, provider):
        report = preview([dict(row, ev=0.999, edge=0.85)])[0]
        candidate = report["recommendations"][0]
        assert report["bet_count"] == 1
        assert candidate["implied_probability"] == .5
        assert candidate["ev"] == .3 and candidate["edge"] == .15
        assert candidate["minimum_playable_odds"] >= 1.05 / .65
        assert candidate["recommended_stake"] == 20
        assert not sub.validate_subscriber_pick(sub.normalize_profile(profile()), candidate)
    for changed in ({"provider_verified": False}, {"provider_event_id": ""}, {"provider_match_status": "unmatched"}):
        assert preview([{**provider, **changed}])[0]["bet_count"] == 0


def test_best_accessible_quote_one_per_event_and_per_subscriber_sizing(quote):
    subscribers = [
        profile(subscriber_id="a", risk_level="aggressive", bankroll=1000),
        profile(subscriber_id="b", sportsbooks="Playdoit", risk_level="conservative", bankroll=300),
        profile(subscriber_id="c", sportsbooks="Other"),
    ]
    rows = [quote, dict(quote, sportsbook="Playdoit", decimal_odds=1.9),
            dict(quote, sportsbook="Other", decimal_odds=2.4),
            dict(quote, market_type="spread", selection="North -1", line=-1, decimal_odds=1.8)]
    results = preview(rows, *subscribers)
    for result, subscriber, book, stake in zip(results, subscribers, ("Caliente", "Playdoit", "Other"), (30, 3, 20)):
        assert result["unique_event_count"] == result["bet_count"] == 1
        assert result["report_row_count"] == 4
        first, *others = result["recommendations"]
        assert first["best_sportsbook"] == first["sportsbook"] == book
        assert first["recommended_stake"] == stake
        assert not sub.validate_subscriber_pick(sub.normalize_profile(subscriber), first)
        assert all(r["recommended_stake"] == 0 for r in others)


def test_repeated_offer_and_newer_worse_offer_never_bypass_daily_cap(quote):
    second = dict(quote, event="East vs West", event_id="b", selection="West", decimal_odds=1.9)
    one = profile(max_daily_bets=1)
    repeated = preview([quote, quote, second], one)[0]
    assert repeated["bet_count"] == 1
    assert repeated["recommendations"][0]["event_id"] == "a"
    new = dict(quote, price_timestamp=datetime.now(timezone.utc).isoformat(), decimal_odds=1.25)
    for rows in ([quote, new, second], [new, second, quote]):
        report = preview(rows, one)[0]
        assert report["bet_count"] == 1
        assert report["recommendations"][0]["event_id"] == "b"
    assert not preview([quote, dict(quote, decimal_odds=2.3)])[0]["bet_count"]


@pytest.mark.parametrize("constraint", [
    {"max_stake_per_bet": 0}, {"max_daily_bets": 0}, {"parlay_preference": "parlay"},
    {"sportsbooks": "Other"}, {"avoid_list": "north"}, {"preferred_sports": "tennis"},
    {"preferred_bet_types": "totals"},
])
def test_individual_exclusions_are_zero_stake_and_explained(quote, constraint):
    report = preview([quote], profile(**constraint))[0]
    assert report["bet_count"] == 0 and sub.NO_BET in report["message"]
    row = report["recommendations"][0]
    assert row["recommended_stake"] == 0 and row["filter_reason"] != "eligible"


def test_current_price_revalidation_catches_changed_inputs(quote):
    subscriber = sub.normalize_profile(profile())
    row = preview([quote])[0]["recommendations"][0]
    for change in ({"recommended_stake": 50}, {"decimal_odds": 1.2}, {"ev": .98},
                   {"price_timestamp": "2001-01-01T00:00:00Z"}, {"selection": "South"}):
        assert sub.validate_subscriber_pick(subscriber, {**row, **change})
    assert sub.validate_subscriber_pick({**subscriber, "sportsbooks": ["playdoit"]}, row)


def test_scores_each_input_once_for_twenty_profiles(monkeypatch, quote):
    original = opt.score_market_row
    calls = []
    def observe(row, **kwargs):
        calls.append(row["event_id"])
        return original(row, **kwargs)

    monkeypatch.setattr(opt, "score_market_row", observe)
    profiles = [profile(subscriber_id=f"s{i}") for i in range(20)]
    report = sub.build_subscriber_intelligence("demo", profiles, market_rows=[quote, dict(quote, event_id="b")])
    assert len(report["subscriber_reports"]) == 20 and calls == ["a", "b"]
    assert report["admin_summary"]["total_bet_recommendations"] == 40


def test_preview_chains_bounded_distinct_and_never_executable(quote):
    rows = [dict(quote, event_id=str(i)) for i in range(60)]
    report = opt.build_market_optimizer_preview("test", rows)
    assert len(report["chain_builder_rows"]) == 50
    for row in report["chain_builder_rows"]:
        assert row["actionable"] is False
        assert "synthetic" in row["pricing_source"]
        assert len(set(row["events"])) == row["leg_count"]
        assert all(int(event) < opt.CHAIN_EVENT_LIMIT for event in row["events"])


def test_csv_export_escapes_text_but_internal_handoff_keeps_data(quote):
    quote["event"] = "=example"
    assert "=example" == opt.parse_csv_text(opt.csv_from_rows([quote]))[0]["event"]
    report = opt.build_market_optimizer_preview("test", [quote])
    assert "'=example" == opt.parse_csv_text(opt.export_market_hunter_csv(report))[0]["event"]
    assert json.loads(opt.export_market_optimizer_json(report))["market_hunter_rows"][0]["event"] == "=example"

@pytest.mark.parametrize("change", [
    {"market_type": "ganador"},
    {"market_type": "spread", "selection": "North -1.5", "line": -1.5},
    {"market_type": "run_line", "selection": "North +1", "line": 1},
    {"market_type": "over_under", "selection": "Under", "line": 3.5},
    {"market_type": "team_total", "selection": "North Over 2.5", "line": 2.5, "team": "North"},
    {"market_type": "player_prop", "selection": "Over 1.5", "line": 1.5, "player": "Ana", "prop_name": "Shots"},
])
def test_exact_market_lines_and_aliases_survive_export_validation(quote, change):
    row = preview([{**quote, **change}])[0]["recommendations"][0]
    assert row["personal_action"] == sub.BET
    assert row["line"] == change.get("line")
    assert not sub.validate_subscriber_pick(sub.normalize_profile(profile()), row)


def test_price_update_can_embed_line_in_selection_or_supply_separate_line(quote):
    first = dict(quote, market_type="total", selection="Over 2.5")
    latest = dict(first, selection="Over", line=2.5, decimal_odds=1.2,
                  price_timestamp=datetime.now(timezone.utc).isoformat())
    assert not preview([first, latest])[0]["bet_count"]


@pytest.mark.parametrize("market_risk, expected", [
    ("LOW", [1, 1, 1]), ("MEDIUM", [0, 1, 1]), ("HIGH", [0, 0, 1]),
])
def test_risk_tiers_filter_market_before_ranking(quote, market_risk, expected):
    subscribers = [profile(subscriber_id=level, risk_level=level)
                   for level in ("conservative", "balanced", "aggressive")]
    reports = preview([dict(quote, risk_level=market_risk)], *subscribers)
    assert [r["bet_count"] for r in reports] == expected
