"""Offline research-ticket chronology, provider correction and isolation tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json

import pytest

from autonomous_betting_agent import forward_ledger as journal


@pytest.fixture
def db(tmp_path):
    return tmp_path / "journal.sqlite"


def at(minutes):
    return datetime(2032, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes)


def capture(db, event, minute=0, *, passed=True, **changes):
    source = dict(
        event_id=str(event), event_start_utc=at(event * 100).isoformat(),
        home_team=f"Home {event}", away_team=f"Away {event}", sport_key="basketball_nba",
        market_type="h2h", prediction=f"Home {event}", decimal_price=1.95, bookmaker="Example",
        model_probability=.55, model_probability_source="market_baseline_only", baseline_probability=.55,
        prediction_timestamp=at(minute - 1).isoformat(), price_timestamp=at(minute - 2).isoformat(),
        baseline_timestamp=at(minute - 2).isoformat())
    source.update(changes)
    limits = dict(model_probability_clean=.5, model_market_edge=0, agent_score=50, scanner_strength_score=40)
    row, = journal.capture_scan([source], [dict(limits, _capture_index=0)], {0} if passed else set(),
                                route="pro_predictor", limits=limits, path=db, now=at(minute))
    return row["prediction_id"]


def ticket(db, kind, *ids):
    return journal.record_ticket(kind, list(ids), path=db, model_version="fixture-v1", now=at(1))


def final(event, minute=None, *, win=True, **changes):
    home, away = f"Home {event}", f"Away {event}"
    return dict(dict(
        id=str(event), commence_time=at(event * 100).isoformat(),
        sport_key="basketball_nba", completed=True, home_team=home, away_team=away,
        last_update=at(minute or event * 100 + 10).isoformat(),
        scores=[dict(name=home, score=100), dict(name=away, score=99 if win else 101)]
    ), **changes)


def records(db, ticket):
    return journal.history(ticket["prediction_id"], path=db)["provider"]


def test_parlay_replay_exact_finals_and_bidirectional_corrections(db):
    a, b = capture(db, 1), capture(db, 2)
    first = ticket(db, "parlay", a, b)
    assert ticket(db, "parlay", b, a) == first
    with pytest.raises(ValueError, match="Conflicting"):
        journal.record_ticket("parlay", [a, b], model_version="changed", path=db, now=at(2))
    assert journal.reconcile_scores([final(1), final(2, away_team="Wrong")], path=db, now=at(220)) == 1
    assert records(db, first)[-1]["grade"] == "pending"
    journal.manual_result(b, "win", previous=journal.history(b, path=db)["forecast"]["sha256"], path=db, now=at(220))
    journal.manual_result(first["prediction_id"], "loss", previous=first["sha256"], path=db, now=at(220))
    assert not journal.reconcile_tickets(path=db, now=at(220))
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(lambda _: journal.reconcile_scores([final(2)], path=db, now=at(221)), range(3))) == 1
    for minute, win in [(222, False), (224, True)]:
        journal.reconcile_scores([final(1, minute, win=win)], path=db, now=at(minute))
    assert not journal.reconcile_scores([final(1, 222, win=False)], path=db, now=at(230))
    history = journal.history(first["prediction_id"], path=db)
    assert history["forecast"] == first
    assert [r["grade"] for r in history["manual"]] == ["loss"]
    assert [r["grade"] for r in history["provider"]] == ["pending", "win", "loss", "win"]
    parent = first
    for row in history["provider"]:
        assert row["previous"] == parent["sha256"]
        assert not row["independently_verified"] and not row["training_allowed"]
        assert not row["promotion_allowed"] and "profit" not in row
        parent = row
    assert row["leg_receipts"][0]["receipt_sha256"] == journal.history(a, path=db)["provider"][-1]["sha256"]
    assert journal.observation_summary(path=db)["kinds"]["parlay"]["observations"] == 1


def test_overlapping_ticket_groups_are_counted_once_per_kind(db):
    a, b = capture(db, 1), capture(db, 2)
    ticket(db, "parlay", a, b)
    ticket(db, "parlay", capture(db, 1), capture(db, 3))
    ticket(db, "chain", a, b)
    journal.reconcile_scores([final(1), final(2), final(3)], now=at(320), path=db)
    counts = journal.observation_summary(path=db)["kinds"]
    assert counts["parlay"]["overlaps"] == counts["parlay"]["unique_observations"] == 1
    assert counts["parlay"]["provider"] == {"win": 1}
    assert counts["chain"]["provider"] == {"abstained": 1}


def test_push_partial_and_void_cannot_invent_repriced_wins(db):
    a = capture(db, 1, market_type="spreads", line_point=-1)
    b = capture(db, 2)
    pair = ticket(db, "parlay", a, b)
    journal.reconcile_scores([final(2), final(1)], path=db, now=at(220))
    assert records(db, pair)[-1]["leg_receipts"][0]["grade"] == "push"
    assert records(db, pair)[-1]["grade"] == "unresolved"
    # The score feed cannot decide bookmaker-specific partial rules. Exercise
    # reconciliation against structured provider history, never owner grades.
    for minute, grade in enumerate(("void", "half_win", "half_loss"), 221):
        with closing(journal._connect(db)) as con, con:
            leg = journal._forecast(con, a)
            previous = journal._history(con, leg, "provider")[-1]["sha256"]
            journal._append(con, leg, grade, "provider", previous, at(minute),
                            source_hash=journal._hash(grade), observed=at(minute))
        assert journal.reconcile_tickets(path=db, now=at(minute)) == 1
        result = records(db, pair)[-1]
        assert result["grade"] == "unresolved" and result["leg_receipts"][0]["grade"] == grade
    assert not journal.reconcile_tickets(path=db, now=at(230))


def test_postponement_cancellation_and_corrected_final(db):
    pair = ticket(db, "parlay", capture(db, 1), capture(db, 2))
    for minute, status in ((30, "postponed"), (40, "cancelled")):
        feed = [final(i, minute, completed=False, scores=[], status=status) for i in (1, 2)]
        journal.reconcile_scores(feed, path=db, now=at(minute))
        assert records(db, pair)[-1]["grade"] == status
    journal.reconcile_scores([final(1), final(2)], path=db, now=at(220))
    assert records(db, pair)[-1]["grade"] == "win"


def test_chain_requires_recheck_between_every_reached_step_and_invalidates_on_correction(db):
    original = [capture(db, i) for i in (1, 2, 3)]
    chain = ticket(db, "chain", *original)
    pid = chain["prediction_id"]
    journal.reconcile_scores([final(1)], path=db, now=at(115))
    for i in (2, 3):
        minute = 100 * (i - 1) + 20
        fresh = capture(db, i, minute, decimal_price=1.75)
        step = journal.confirm_chain_step(pid, fresh, path=db, now=at(minute))
        assert step["step_index"] == i - 1
        assert journal.confirm_chain_step(pid, fresh, path=db, now=at(minute)) == step
        journal.reconcile_scores([final(i)], path=db, now=at(100 * i + 15))
    assert len(journal.history(pid, path=db)["steps"]) == 2
    result = records(db, chain)[-1]
    assert result["grade"] == "win"
    assert result["leg_receipts"][-1]["prediction_id"] == fresh
    assert result["leg_receipts"][-1]["step_sha256"] == step["sha256"]
    journal.reconcile_scores([final(1, 320, win=False)], path=db, now=at(321))
    assert records(db, chain)[-1]["grade"] == "loss"
    assert len(records(db, chain)[-1]["leg_receipts"]) == 1
    journal.reconcile_scores([final(1, 322)], path=db, now=at(323))
    assert records(db, chain)[-1]["grade"] == "abstained"
    assert journal.history(pid, path=db)["forecast"] == chain


@pytest.mark.parametrize("changes", [
    {"bookmaker": "Other"}, {"event_start_utc": at(201).isoformat()},
    {"prediction": "Away 2"}, {"prediction_timestamp": at(115).isoformat()},
    {"baseline_timestamp": at(115).isoformat()}, {"price_timestamp": at(115).isoformat()},
    {"passed": False}, {"baseline_timestamp": None},
])
def test_no_borrowed_quotes_or_stale_chain_refresh(db, changes):
    chain = ticket(db, "chain", capture(db, 1), capture(db, 2))
    journal.reconcile_scores([final(1)], path=db, now=at(115))
    fresh = capture(db, 2, 118, **changes)
    with pytest.raises(ValueError):
        journal.confirm_chain_step(chain["prediction_id"], fresh, path=db, now=at(118))
    assert journal.reconcile_tickets(path=db, now=at(200)) == 1
    assert records(db, chain)[-1]["grade"] == "abstained"


def test_chain_stop_before_later_steps_and_no_advancement_from_owner_claim(db):
    a = capture(db, 1)
    chain = ticket(db, "chain", a, capture(db, 2))
    journal.manual_result(a, "win", previous=journal.history(a, path=db)["forecast"]["sha256"], path=db, now=at(110))
    fresh = capture(db, 2, 115)
    with pytest.raises(ValueError):
        journal.confirm_chain_step(chain["prediction_id"], fresh, path=db, now=at(116))
    journal.reconcile_scores([final(1, win=False)], path=db, now=at(120))
    assert records(db, chain)[-1]["grade"] == "loss"
    assert journal.reconcile_scores([final(2)], path=db, now=at(230)) == 2
    assert len(records(db, chain)) == 1


def test_only_baseline_components_get_large_normalized_field_allowance():
    raw = json.dumps({"books": [{"book_key": f"book{i}", "sportsbook": "Example",
                                 "price_timestamp": at(0).isoformat(), "decimal_odds": [1.91, 2.0]}
                                for i in range(100)]})
    assert len(raw) > 10000
    assert journal._scan_value("baseline_components_json", raw) == raw
    with pytest.raises(ValueError):
        journal._scan_value("bookmaker", raw)
    with pytest.raises(ValueError):
        journal._scan_value("baseline_components_json", raw * 100)


def test_repeated_score_poll_keeps_recheck_valid_and_ignores_out_of_order_corrections(db):
    chain = ticket(db, "chain", capture(db, 1), capture(db, 2))
    journal.reconcile_scores([final(1)], path=db, now=at(115))
    fresh = capture(db, 2, 120)
    pid = chain["prediction_id"]
    step = journal.confirm_chain_step(pid, fresh, path=db, now=at(120))
    replay = journal.history(pid, path=db)
    assert replay["reassessments"][0]["prediction_id"] == fresh
    pending = replay["provider"][-1]
    assert pending["grade"] == "pending" and pending["reason"] == "await_step_result"
    assert pending["leg_receipts"][1]["step_sha256"] == step["sha256"]
    duplicate = final(1, 125, scores=list(reversed(final(1)["scores"])), other="irrelevant")
    assert not journal.reconcile_scores([duplicate], path=db, now=at(130))
    assert not journal.reconcile_scores([final(1, 124, win=False)], path=db, now=at(131))
    assert journal.history(pid, path=db) == replay
    journal.reconcile_scores([final(2)], path=db, now=at(220))
    assert records(db, chain)[-1]["grade"] == "win"
    changed_score = final(1, 222, scores=[dict(name="Home 1", score=102), dict(name="Away 1", score=99)])
    assert journal.reconcile_scores([changed_score], path=db, now=at(225)) == 1
    assert records(db, chain)[-1]["grade"] == "abstained"
    with pytest.raises(ValueError, match="Superseded"):
        journal.confirm_chain_step(pid, fresh, path=db, now=at(226))


def test_historical_missing_step_does_not_count_later_wins(db):
    chain = ticket(db, "chain", capture(db, 1), capture(db, 2))
    assert journal.reconcile_tickets(path=db, now=at(120)) == 0
    assert journal.reconcile_tickets(path=db, now=at(205)) == 1
    assert records(db, chain)[-1]["grade"] == "abstained"
    journal.reconcile_scores([final(1), final(2)], path=db, now=at(220))
    assert records(db, chain)[-1]["grade"] == "abstained"
    with pytest.raises(ValueError):
        journal.confirm_chain_step(chain["prediction_id"], chain["leg_ids"][1], path=db, now=at(220))


def test_tied_correction_retracts_an_existing_winning_observation(db):
    a, b = capture(db, 1), capture(db, 2)
    pair = ticket(db, "parlay", a, b)
    journal.reconcile_scores([final(1), final(2)], path=db, now=at(220))
    tied = final(1, 225, scores=[dict(name="Home 1", score=99), dict(name="Away 1", score=99)])
    assert journal.reconcile_scores([tied], path=db, now=at(225)) == 1
    assert [r["grade"] for r in records(db, pair)] == ["win", "pending"]
    assert journal.observation_summary(path=db)["kinds"]["parlay"]["provider"] == {"pending": 1}
    assert not journal.reconcile_scores([tied], path=db, now=at(226))
    assert journal.reconcile_scores([final(1, 230, win=False)], path=db, now=at(231)) == 1
    assert [r["grade"] for r in records(db, pair)] == ["win", "pending", "loss"]


def test_cannot_add_plan_after_a_postponement_is_known(db):
    a, b = capture(db, 1), capture(db, 2)
    journal.reconcile_scores([final(1, 10, completed=False, status="postponed", scores=[])], path=db, now=at(11))
    with pytest.raises(ValueError, match="schedule change"):
        journal.record_ticket("parlay", [a, b], model_version="fixture-v1", path=db, now=at(12))
