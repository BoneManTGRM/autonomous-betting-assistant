"""Offline tickets and model evidence for checking bounded search against enumeration."""
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations
from math import prod

import pytest

from autonomous_betting_agent import parlay_engine as engine

NOW = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
STAMP = (NOW - timedelta(minutes=4)).isoformat()


def leg(i, **fields):
    return {
        "event": f"Alpha{i} vs Beta{i}", "event_id": f"E{i}", "sport": "Soccer",
        "selection": f"Alpha{i}", "market_type": "moneyline", "decimal_odds": 2.0,
        "model_probability": .6, "sports_analysis_supported": True, "model_probability_source": "strength",
        "sportsbook": "Book A", "source_mode": "manual_verified", "manual_attestation": True,
        "verification_method": "manual", "price_timestamp": STAMP,
        "event_start_utc": (NOW + timedelta(hours=3)).isoformat(), **fields,
    }


def quote(rows, **changes):
    return {
        "ticket_id": engine.ticket_key(rows), "selection_keys": [engine.selection_key(r) for r in rows],
        "sportsbook": rows[0]["sportsbook"], "decimal_odds": 2.0 ** len(rows),
        "source_mode": "manual_verified", "manual_attestation": True, "price_timestamp": STAMP, **changes,
    }


def model(rows, p=None, **changes):
    return {
        "ticket_id": engine.ticket_key(rows), "method": "conditional" if p else "independent",
        "probability": p or prod(r["model_probability"] for r in rows),
        "probability_lower": (p or prod(r["model_probability"] for r in rows)) * .94,
        "model_version": "fixture", "validation_id": "fixture", "validated": True,
        "modeled_at_utc": STAMP, **changes,
    }


def test_indexed_ticket_beats_estimates_under_one_evaluation_budget(monkeypatch):
    high = [leg(i, decimal_odds=2.5) for i in range(100)]
    low = [leg(i) for i in range(100, 106)]
    ticket = quote(low)
    observations = []
    evaluate = engine._evaluate

    def inspect(*args, **kwargs):
        observations.append(args[2])
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(engine, "_evaluate", inspect)
    for rows in (high + low, low + high, list(reversed(low + high))):
        observations.clear()
        result, = engine.search_parlays(rows, now=NOW, sizes=range(2, 7), tickets=[ticket],
                                        joints=[model(low)], budget=1)
        assert observations == [ticket["ticket_id"]]
        assert result["status"] == "PLAYABLE" and len(result["items"]) == 6
        assert result["price"] == ticket["decimal_odds"]
    assert engine.ticket_identity(low) == {
        "ticket_id": ticket["ticket_id"], "selection_keys": sorted(ticket["selection_keys"]),
    }


def test_all_quoted_tickets_match_the_exhaustive_oracle_and_do_not_repeat():
    rows = [leg(i, decimal_odds=1.9 + i / 20) for i in range(6)]
    # Several sizes and varying book-specific price changes. Some prices are unprofitable.
    choices = [list(c) for n in (2, 3, 4, 5) for c in combinations(rows, n) if rows[0] in c]
    tickets = [quote(c, decimal_odds=(1.3 if i % 5 == 0 else 2 ** len(c) + i / 30))
               for i, c in enumerate(choices)]
    proofs = [model(c) for c in choices]
    expected = {
        q["ticket_id"]: engine.analyze_parlay(c, now=NOW, ticket=q, joint=m,
                                              removal_tickets=tickets, removal_joints=proofs)
        for q, m, c in zip(tickets, proofs, choices)
    }
    options = dict(now=NOW, limit=100, budget=len(tickets), anchor_key=engine.selection_key(rows[0]),
                   include_rejected=True)
    results = engine.search_parlays(rows, tickets=tickets, joints=proofs, **options)
    assert len(results) == len(expected)
    assert {r["ticket_id"]: r for r in results} == expected
    assert results == engine.search_parlays(reversed(rows), tickets=reversed(tickets),
                                            joints=reversed(proofs), **options)
    # If the search continues past the quoted set, replaying a receipt cannot use up another slot.
    full = engine.search_parlays(rows, tickets=tickets, joints=proofs, now=NOW, limit=100, include_rejected=True)
    assert len(full) == len({r["ticket_id"] for r in full}) == 56


def test_legacy_event_hints_are_usable_only_with_matching_selection_digest_and_book():
    exact = [leg(7), leg(8)]
    rows = [leg(i, decimal_odds=2.2) for i in range(7)] + exact
    ticket = quote(exact, leg_event_ids=["E8", "E7"])
    del ticket["selection_keys"]
    result, = engine.search_parlays(rows, tickets=[ticket], joints=[model(exact)], now=NOW, budget=1)
    assert result["status"] == "PLAYABLE" and result["ticket_id"] == ticket["ticket_id"]
    for wrong in [dict(ticket, ticket_id=engine.ticket_key(rows[:2])), dict(ticket, sportsbook="Book B")]:
        result, = engine.search_parlays(rows, tickets=[wrong], joints=[model(exact)], now=NOW, budget=1)
        assert result["status"] != "PLAYABLE"


def test_permutation_invariance_across_books_and_anchors():
    rows = [leg(0), leg(1)]
    other = [dict(r, sportsbook="Book B") for r in rows]
    tickets = [quote(rows, decimal_odds=3.4), quote(other, decimal_odds=3.7)]
    for ordering in permutations(rows + other):
        for quotes in (tickets, list(reversed(tickets))):
            results = engine.search_parlays(ordering, now=NOW, tickets=quotes, joints=[model(rows)],
                                            budget=2, sizes=(2,), anchor_key=engine.selection_key(rows[0]))
            assert [(r.get("sportsbook"), r["price"]) for r in results] == [("Book B", 3.7), ("Book A", 3.4)]
            assert all(all(item["sportsbook"] == r["sportsbook"] for item in r["items"]) for r in results)
    for options in [dict(anchor_key=engine.selection_key(leg(9))), dict(sizes=(3,)), dict(budget=0)]:
        assert not engine.search_parlays(rows, now=NOW, tickets=tickets, joints=[model(rows)], **options)


@pytest.mark.parametrize("change", [
    {"decimal_odds": 2.4}, {"market_status": "suspended"}, {"price_timestamp": "invalid"},
    {"sportsbook": None, "book": "Book A", "market_status": "suspended"},
    {"sportsbook": "Book B", "quote_book": "Book A", "market_status": "suspended"},
    {"sportsbook": "Book B", "best_bookmaker": "Book A", "ticket_status": "suspended"},
])
def test_later_or_ambiguous_replacement_cannot_leave_old_ticket_playable(change):
    rows = [leg(0), leg(1)]
    old = quote(rows)
    changed = {**old, "price_timestamp": NOW.isoformat(), **change}
    for ordering in permutations((old, changed)):
        assert not any(r["status"] == "PLAYABLE" for r in engine.search_parlays(
            rows, tickets=ordering, joints=[model(rows)], now=NOW, budget=1))


@pytest.mark.parametrize("change", [
    {"selection_keys": ["wrong"]}, {"verified_book": "Another book"}, {"is_synthetic": True},
    {"quote_book": "Another book"}, {"odds_status": "suspended"}, {"market_verified": False},
])
def test_denied_ticket_fields_never_bind(change):
    rows = [leg(0), leg(1)]
    decision = engine.analyze_parlay(rows, ticket=quote(rows, **change), joint=model(rows), now=NOW)
    assert decision["status"] != "PLAYABLE" and decision["estimated_price"]


def test_same_event_model_cannot_override_contradictory_identity_or_marginals():
    a = leg(1)
    b = leg(1, market_type="total", line=2.5, selection="Over")
    for change in ({"event_start_utc": (NOW + timedelta(hours=4)).isoformat()},
                   {"event": "Another vs Different"}, {"sport": "Basketball"}):
        rows = [a, dict(b, **change)]
        decision = engine.analyze_parlay(rows, ticket=quote(rows), joint=model(rows, .4), now=NOW)
        assert decision["status"] == "NO BET"
    rows = [a, b]
    for wrong in ({"selection_keys": ["wrong"]}, {"leg_event_ids": ["E1", "E2"]}):
        result = engine.analyze_parlay(rows, ticket=quote(rows), joint=model(rows, .4, **wrong), now=NOW)
        assert result["status"] == "NO BET"
    result = engine.analyze_parlay(rows, ticket=quote(rows), joint=model(rows, .4), now=NOW)
    assert result["status"] == "PLAYABLE"


def test_over_under_middle_cannot_be_assigned_arbitrary_joint_probability():
    rows = [leg(1, market_type="total", line=2.5, selection="Over"),
            leg(1, market_type="total", line=3.5, selection="Under")]
    # P(X > 2.5 or X < 3.5) = 1, so their intersection is .6 + .6 - 1.
    for p in (.3, .45):
        result = engine.analyze_parlay(rows, ticket=quote(rows), joint=model(rows, p), now=NOW)
        assert result["status"] == "NO BET"
    correctly_priced = engine.analyze_parlay(rows, ticket=quote(rows, decimal_odds=6),
                                              joint=model(rows, .2), now=NOW)
    assert correctly_priced["status"] == "PLAYABLE"


def test_current_ticket_must_cover_the_latest_leg_price():
    rows = [leg(1), leg(2)]
    changed = dict(rows[0], price_timestamp=NOW.isoformat(), decimal_odds=1.9)
    for observations in permutations([changed, *rows]):
        old, = engine.search_parlays(observations, tickets=[quote(rows)], joints=[model(rows)], now=NOW)
        assert old["status"] == "RESEARCH" and old["estimated_price"]
        fresh, = engine.search_parlays(observations, tickets=[quote(rows, price_timestamp=NOW.isoformat())],
                                       joints=[model(rows)], now=NOW)
        assert fresh["status"] == "PLAYABLE"


@pytest.mark.parametrize("first,second", [
    (leg(1), leg(1, selection="Beta1 -1.5", market_type="spread", line=-1.5)),
    (leg(1), leg(1, selection="Alpha1 +1.5", market_type="spread", line=1.5)),
    (leg(1, market_type="team_total", team="Alpha1", selection="Alpha1 Over", line=4.5),
     leg(1, market_type="total", selection="Under", line=2.5)),
    (leg(1, market_type="team_total", team="Alpha1", selection="Alpha1 Under", line=4.5),
     leg(1, market_type="total", selection="Under", line=2.5)),
    (leg(1), leg(1, event="Alpha1 vs Different", market_type="total", selection="Over", line=2.5)),
])
def test_conditional_evidence_cannot_rescue_conflicting_or_nested_markets(first, second):
    for pair in permutations([first, second]):
        result = engine.analyze_parlay(pair, now=NOW, ticket=quote(pair), joint=model(pair, .4))
        assert result["status"] == "NO BET" and result["confidence"] is None


def test_conditional_cannot_bind_to_a_newer_forecast_or_a_contradictory_bound():
    a = leg(1)
    b = leg(1, selection="Over", market_type="total", line=2.5)
    rows = [a, b]
    for changed, evidence in [
        (dict(b, prediction_timestamp=NOW.isoformat()), model(rows, .4)),
        (b, model(rows, .4, probability_upper=.3)),
    ]:
        result = engine.analyze_parlay([a, changed], now=NOW, ticket=quote(rows), joint=evidence)
        assert result["status"] == "NO BET"


PROVIDER = dict(source_mode="provider", manual_attestation=False, provider="Test feed", provider_verified=True)


@pytest.mark.parametrize("change", [
    {"is_stale": True}, {"odds_stale": True}, {"event_status": "cancelled"},
    {"result_status": "settled"}, {"provider_match_status": "unmatched"},
    {"verification_method": "estimated"}, {**PROVIDER, "current_provider_verified": False},
    {"final_action": "NO BET"}, {"superseded_quote": True}, {"duplicate_quote": True},
    {"report_accounting_quarantined": True}, {"unsupported_market": True},
    {"event_started": True}, {"publish_ready": False}, {"grade": "WIN"},
    {"event_start_utc": NOW.isoformat()}, {"event_start_utc": "invalid"},
    {"start_time": (NOW + timedelta(days=2)).isoformat()}, {"api_match_status": "not-matched"},
    {"settlement_status": "settled"}, {"line_verified": False}, {"operator_attestation": "no"},
    {"price_verification_method": "provider"}, {**PROVIDER, "verification_method": "estimated"},
    {**PROVIDER, "api_provider": "Wrong feed"}, {"report_source_mode": "uploaded"},
    {"expected_value_per_unit": -0.1}, {"market_freshness_status": "stale"},
    {"report_verification_class": "AUDIT_ONLY"}, {"price_status": "expired"},
    {"ticket_status": "rejected"}, {"ticket_status": "withdrawn"}, {"quote_status": "superseded"},
    {"quote_status": "invalid"}, {"quote_status": "not_matched"}, {"quote_status": "estimated"},
    {"quote_status": "declined"}, {"settlement_status": "VOIDED"}, {"is_estimated": True},
    {"event_status": "abandoned"}, {"is_cancelled": True}, {"cancelled": True}, {"settled": True},
    {"ticket_status": "closed"}, {"quote_status": "stale"}, {"provider_match_status": "not_verified"},
])
def test_combined_ticket_veto_survives_valid_legs_and_earlier_quote(change):
    rows = [leg(0), leg(1)]
    old = quote(rows)
    denied = quote(rows, decimal_odds=3.9, price_timestamp=NOW.isoformat(), **change)
    result = engine.analyze_parlay(rows, ticket=denied, joint=model(rows), now=NOW)
    assert result["status"] == "RESEARCH" and result["estimated_price"]
    assert result["price"] == 4 and "fresh exact sportsbook ticket required" in result["reasons"]
    assert "expires_at_utc" not in result
    for order in permutations((old, denied)):
        assert not any(r["status"] == "PLAYABLE" for r in engine.search_parlays(
            rows, tickets=order, joints=[model(rows)], now=NOW, budget=1))


@pytest.mark.parametrize("fields", [
    {"verification_method": "manual", "price_attested": True},
    {**PROVIDER, "current_provider_verified": True, "verification_method": "automated_provider"},
])
def test_current_ticket_can_match_first_of_different_leg_start_times(fields):
    rows = [leg(0, event_start_utc=(NOW + timedelta(hours=5)).isoformat()), leg(1)]
    ticket = quote(rows, event_start_utc=rows[1]["event_start_utc"], is_stale=False,
                   result_status="pending", market_status="open", quote_status="verified", ticket_status="active", **fields)
    decision = engine.analyze_parlay(rows, ticket=ticket, joint=model(rows), now=NOW)
    assert decision["status"] == "PLAYABLE" and not decision["estimated_price"]


def test_cancelled_reduced_ticket_cannot_supply_exact_removal_price():
    rows = [leg(0), leg(1), leg(2)]
    removed = quote(rows[:2], decimal_odds=3.9, event_status="cancelled")
    full = engine.analyze_parlay(rows, now=NOW, ticket=quote(rows), joint=model(rows),
                                 removal_tickets=[removed])
    assert full["status"] == "PLAYABLE"
    assert all(c["without_price_estimated"] and c["without_price"] == 4 for c in full["contributions"])
