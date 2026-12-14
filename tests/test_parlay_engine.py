"""All observations are local synthetic examples, not measured validation evidence."""
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations
from math import prod

import pytest

from autonomous_betting_agent.multi_leg_report import build, format_items
from autonomous_betting_agent.parlay_engine import (
    analyze_parlay, decimal_price, model_probability, search_parlays, selection_key, ticket_key,
)

NOW = datetime(2026, 8, 31, 16, 5, tzinfo=timezone.utc)
OBSERVED = "2026-08-31T16:00:00Z"


def leg(i, **updates):
    return {
        "event": f"Home{i} vs Away{i}", "event_id": f"Event-{i}", "sport": "Soccer",
        "selection": f"Home{i}", "market_type": "moneyline", "decimal_odds": 2.0,
        "model_probability": .6, "probability_lower": .55, "sports_analysis_supported": True,
        "sportsbook": "Example", "model_probability_source": "strength",
        "source_mode": "manual_verified", "manual_attestation": True, "verification_method": "manual",
        "captured_at_utc": OBSERVED, "event_start_utc": "2026-08-31T20:00:00Z", **updates,
    }


def receipt(rows, **updates):
    return {"ticket_id": ticket_key(rows), "decimal_odds": 3.6, "sportsbook": "Example",
            "captured_at_utc": OBSERVED, "source_mode": "manual_verified", "manual_attestation": True, **updates}


def proof(rows, **updates):
    return {"ticket_id": ticket_key(rows), "method": "independent", "validated": True,
            "validation_id": "fixture", "model_version": "fixture-v1", "modeled_at_utc": OBSERVED,
            "probability": prod(model_probability(r) for r in rows), "probability_lower": .33, **updates}


def pair():
    return [leg(1), leg(2)]


def test_probability_uses_explicit_units_no_label_substitution_or_clamp():
    assert model_probability({"model_probability": "1%", "confidence": "98%"}) == .01
    assert model_probability({"model_probability": "0.1%", "confidence": 1}) == .001
    assert model_probability({"model_probability": ".997", "confidence": "low"}) == .997
    assert model_probability({"model_probability": .6, "calibrated_probability": ".57"}) == .57
    assert model_probability({"confidence": "Strong"}) is None
    assert model_probability({"confidence": .81}) is None
    for v in ("101%", "-1%", "0%", "nan", "inf", ".7%%", "60"):
        assert model_probability({"model_probability": v}) is None
    assert decimal_price({"decimal_odds": 110}) == 110
    assert decimal_price({"american_odds": -125}) == 1.8
    assert decimal_price({"decimal_odds": 2, "american_odds": 140}) is None


def test_lookthrough_ev_and_quote_sensitivity():
    rows = pair()
    result = analyze_parlay(rows, now=NOW, ticket=receipt(rows), joint=proof(rows))
    assert result["status"] == "PLAYABLE" and not result["estimated_price"]
    assert result["confidence"] == .36
    assert result["fair_odds"] == result["break_even_price"] == 1 / .36
    assert result["implied_probability"] == 1 / 3.6
    assert result["estimated_ev"] == pytest.approx(.296)
    assert result["uncertainty_adjusted_ev"] == pytest.approx(.188)
    assert result["price_sensitivity"] == .36
    assert result["expires_at_utc"] == "2026-08-31T16:15:00+00:00"
    for c in result["contributions"]:
        assert c["probability_cost"] == pytest.approx(.24)
        assert c["without_probability"] == c["conditional_probability"] == .6
        assert c["single_ev"] == c["without_ev"] == pytest.approx(.2)
        assert c["probability_lower"] == .55
    assert analyze_parlay(rows, now=NOW, ticket=receipt(rows, decimal_odds=2.7),
                          joint=proof(rows))["status"] == "NO BET"
    thin = analyze_parlay(rows, now=NOW, ticket=receipt(rows, decimal_odds=3.0), joint=proof(rows))
    assert thin["estimated_ev"] > 0 and thin["status"] == "NO BET"
    assert "non-positive uncertainty-adjusted EV" in thin["reasons"]


@pytest.mark.parametrize("bad", [
    {"ticket_id": None, "leg_event_ids": ["Event-1", "Event-2"]},
    {"sportsbook": "Another"}, {"book": "Another"}, {"price": 3.8}, {"captured_at_utc": "now"},
    {"captured_at_utc": (NOW - timedelta(minutes=15)).isoformat()},
    {"expires_at_utc": NOW.isoformat()}, {"estimated_price": True}, {"market_status": "suspended"},
    {"captured_at_utc": (NOW + timedelta(seconds=1)).isoformat()}, {"manual_attestation": False},
])
def test_ticket_requires_fresh_exact_matching_quote(bad):
    rows = pair()
    result = analyze_parlay(rows, now=NOW, ticket=receipt(rows, **bad), joint=proof(rows))
    assert result["status"] == "RESEARCH"
    assert result["estimated_price"] and result["price"] == 4
    assert "fresh exact sportsbook ticket required" in result["reasons"]


@pytest.mark.parametrize("bad", [
    {"method": "unknown"}, {"probability": .45}, {"validated": False}, {"probability_lower": .37},
    {"validation_id": ""}, {"model_version": ""}, {"ticket_id": "another"},
    {"modeled_at_utc": (NOW + timedelta(seconds=1)).isoformat()}, {"modeled_at_utc": "unknown"},
])
def test_independence_and_bound_need_evidence_even_for_distinct_events(bad):
    rows = pair()
    result = analyze_parlay(rows, now=NOW, ticket=receipt(rows), joint=proof(rows, **bad))
    assert result["status"] == "RESEARCH" and result["confidence"] == .36


def test_same_event_requires_conditional_evidence_and_rejects_impossible_intersections():
    rows = [leg(1), leg(1, selection="Over 2.5", market_type="total", line=2.5)]
    ticket = receipt(rows)
    for p in (.1, .7):  # Outside [max(0, .6+.6-1), min(.6,.6)].
        assert analyze_parlay(rows, now=NOW, ticket=ticket, joint=proof(
            rows, method="conditional", probability=p, probability_lower=p - .01))["status"] == "NO BET"
    for evidence in (None, proof(rows)):
        result = analyze_parlay(rows, now=NOW, ticket=ticket, joint=evidence)
        assert result["status"] == "NO BET" and result["confidence"] is None
    validated = proof(rows, method="conditional", probability=.42, probability_lower=.39)
    result = analyze_parlay(rows, now=NOW, ticket=ticket, joint=validated)
    assert result["status"] == "PLAYABLE" and result["confidence"] == .42
    assert result["contributions"][0]["conditional_probability"] == .7
    without_price = analyze_parlay(rows, now=NOW, joint=validated)
    assert without_price["status"] == "RESEARCH" and without_price["price"] is None


def total(i, side, line=2.5):
    return leg(i, selection=side, market_type="total", line=line)


def test_contract_and_dependency_scope():
    a, b = total(1, "Over"), total(2, "Under")
    assert selection_key(a) == selection_key(dict(a, selection="OVER 2.50", line=None))
    assert selection_key(a) != selection_key(dict(a, line=3.5))
    assert selection_key(a) != selection_key(dict(a, period="half"))
    assert ticket_key([a, b]) == ticket_key([b, a])
    assert analyze_parlay([a, b], now=NOW)["status"] == "RESEARCH"
    for changed, issue in ((a, "duplicate selection"), (total(1, "Under"), "mutually exclusive selections"),
                           (total(1, "Over", 3.5), "overlapping exposure")):
        result = analyze_parlay([a, changed], now=NOW)
        assert result["status"] == "NO BET" and issue in result["reasons"]
    for changed in (dict(b, event=a["event"]), dict(b, event="Home1 vs Away2"), dict(b, injury_dependency=True)):
        assert analyze_parlay([a, changed], now=NOW)["confidence"] is None


def test_negative_ev_cannot_hide_behind_supplied_positive_values_or_payouts():
    negative = leg(1, decimal_odds=1.25, ev=.35, edge=.06)
    assert build([negative, leg(2, decimal_odds=4)], now=NOW) is None
    assert build([leg(1, decimal_odds=1.25), leg(2, decimal_odds=1.25)], now=NOW) is None
    assert build([leg(1, model_probability=None, confidence=.9), leg(2)], now=NOW) is None
    assert build([leg(1), leg(2, expires_at_utc=NOW.isoformat())], now=NOW) is None


def test_round_robin_search_matches_exhaustive_fixture_and_permutation():
    rows = [leg(i, decimal_odds=2 + i / 10) for i in range(1, 7)]
    rows.append(leg(6, selection="Away6", decimal_odds=3.2))
    expected = set()
    for n in (2, 3, 4, 5, 6):
        for combo in combinations(rows, n):
            if len({r["event"] for r in combo}) == n:
                expected.add(ticket_key(combo))
    results = search_parlays(rows, sizes=range(2, 7), now=NOW, limit=500)
    assert {r["ticket_id"] for r in results} == expected
    assert len(results) == len(expected)
    assert {len(r["items"]) for r in results} == {2, 3, 4, 5, 6}
    assert results == search_parlays(reversed(rows), sizes=range(2, 7), now=NOW, limit=500)
    for perm in permutations(rows[-3:]):
        result = build(perm, now=NOW, sizes=(2,))
        assert result["ticket_id"] == ticket_key([rows[-3], rows[-1]])
    assert len(search_parlays(rows, now=NOW, budget=7)) <= 7


def test_best_ranked_conflict_cannot_hide_next_compatible_ticket_or_remove_last_leg():
    rows = [leg(1), leg(2), leg(3), leg(3, selection="Away3", decimal_odds=2.3)]
    trio = rows[:3]
    options = dict(now=NOW, tickets=[receipt(trio, decimal_odds=7.5)],
                   joints=[proof(trio, probability_lower=.19)])
    best = build(rows, **options)
    assert best["status"] == "PLAYABLE" and len(best["items"]) == 3
    for limit in range(1, 7):
        for language in ("es-MX", "en"):
            lines = format_items(rows, language, limit=limit, **options)
            assert len(lines) <= limit
            assert all(r["event"] in " ".join(lines) for r in trio)
            assert "7.5" in " ".join(lines)


def test_newer_negative_quote_or_conflicting_same_time_blocks_old_leg():
    a, b = pair()
    for stamp in (OBSERVED, NOW.isoformat()):
        changed = dict(a, captured_at_utc=stamp, decimal_odds=1.1)
        for records in permutations((a, b, changed)):
            assert not search_parlays(records, now=NOW, tickets=[receipt([a,b])], joints=[proof([a,b])])


def test_conditionals_and_value_after_removal_need_actual_subset_observations():
    rows = [leg(1), total(1, "Over"), leg(2)]
    model = proof(rows, method="conditional", probability=.25, probability_lower=.23)
    full = receipt(rows, decimal_odds=5)
    without = analyze_parlay(rows, now=NOW, ticket=full, joint=model)
    assert without["status"] == "PLAYABLE"
    assert all(c["without_ev"] is None and c["conditional_probability"] is None for c in without["contributions"])
    subset = rows[:2]
    priced = analyze_parlay(rows, now=NOW, ticket=full, joint=model,
                             removal_tickets=[receipt(subset, decimal_odds=3.1)],
                             removal_joints=[proof(subset, method="conditional", probability=.4)])
    effect, = [c for c in priced["contributions"] if c["selection_key"] == selection_key(rows[-1])]
    assert effect["conditional_probability"] == .625
    assert effect["without_ev"] == pytest.approx(.24)
    assert not effect["without_price_estimated"]
    assert effect["ev_contribution"] == pytest.approx(.01)


def test_bound_search_to_anchor_while_still_trying_alternatives():
    rows = [leg(i, decimal_odds=2 + i / 10) for i in range(6)]
    expected = {ticket_key([rows[0], other]) for other in rows[1:]}
    results = search_parlays(rows, anchor_key=selection_key(rows[0]), sizes=(2,), now=NOW, budget=5)
    assert {r["ticket_id"] for r in results} == expected
    assert not search_parlays(rows, now=NOW, anchor_key="absent")
    assert not search_parlays([], now=NOW)


def test_ticket_replacement_conflicts_are_book_specific_and_time_ordered():
    rows = pair()
    example = receipt(rows)
    another = receipt(rows, sportsbook="Another")
    for tickets in permutations([example, another]):
        assert build(rows, now=NOW, tickets=tickets, joints=[proof(rows)])["status"] == "PLAYABLE"
    clash = receipt(rows, decimal_odds=3.1)
    for tickets in permutations([example, clash]):
        assert build(rows, now=NOW, tickets=tickets, joints=[proof(rows)])["status"] == "RESEARCH"
    downgrade = receipt(rows, decimal_odds=2, captured_at_utc=NOW.isoformat())
    for tickets in permutations([example, downgrade]):
        assert not build(rows, now=NOW, tickets=tickets, joints=[proof(rows)])


def test_diagnostic_and_explicit_rejection_reasons_and_boundaries():
    rows = [leg(1), leg(1, selection="Away1")]
    result, = search_parlays(rows, now=NOW, include_rejected=True)
    assert result["status"] == "NO BET" and "mutually exclusive selections" in result["reasons"]
    assert analyze_parlay([], now=NOW)["status"] == "NO BET"
    assert analyze_parlay([leg(i) for i in range(13)], now=NOW)["status"] == "NO BET"
    for f in (analyze_parlay, search_parlays):
        with pytest.raises(ValueError):
            f(rows, now=NOW.replace(tzinfo=None))


def test_stale_joint_evidence_cannot_silently_become_independence():
    rows = pair()
    stale = proof(rows, method="conditional", modeled_at_utc="2026-08-31T15:00:00Z")
    result = analyze_parlay(rows, now=NOW, ticket=receipt(rows), joint=stale)
    assert result["status"] == "NO BET"
    assert result["confidence"] is None


def test_duplicate_timeless_research_rows_do_not_displace_remaining_candidate():
    rows = [dict(r, captured_at_utc=None) for r in pair()]
    result, = search_parlays(rows + rows, now=NOW)
    assert result["status"] == "RESEARCH" and len(result["items"]) == 2
    spanish = " ".join(format_items(rows, "es-MX", now=NOW))
    assert "Ganador" in spanish and "moneyline" not in spanish
