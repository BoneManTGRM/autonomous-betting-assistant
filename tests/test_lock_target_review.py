"""The target cohort uses one original straight lock, before any grading."""
from datetime import datetime, timezone
import json

import pytest

from autonomous_betting_agent.local_calibration_review import review_calibration
from autonomous_betting_agent.odds_lock_tools import proof_hash, proof_id_from_hash


NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


def lock(**changes):
    row = dict(ledger_type="official", sport="soccer", event="Private A vs Private B",
               event_start_utc="2026-05-10T19:00:00Z", locked_at_utc="2026-05-09T12:00:00Z",
               prediction="Private B", market_type="h2h", decimal_price=2.2, model_probability=.8,
               bookmaker="Private Book", agent_decision="play_small", grade="win")
    row.update(changes)
    row["proof_hash"] = proof_hash(row)
    row["proof_id"] = proof_id_from_hash(row["proof_hash"])
    return row


def audit(rows, **kwargs):
    return review_calibration(rows, now=NOW, **kwargs)["target_audit"]


def test_first_precedes_threshold_outcome_and_utc_date_count():
    early = lock(grade="loss", model_probability=.69, learned_model_probability=.96,
                 event_id="private-id", locked_at_utc="2026-05-08T23:00:00-04:00")
    late = lock(prediction="Private A", event="  private a VS  PRIVATE B ",
                event_start_utc="2026-05-10T14:00:00-05:00", event_id="different", model_probability=.99)
    other = lock(event="Private C vs Private D", event_id="private-id", decimal_price=1.6)
    rows = [late, other, early]
    report = review_calibration(rows, now=NOW)
    assert report["scored"] == 3 and report["events"] == 2
    target = report["target_audit"]
    assert target == audit(reversed(rows))
    assert target["population"] == target["eligible"] == 2
    all_rows, seventy, eighty, ninety = target["rows"]
    assert all_rows["decided"] == 2 and all_rows["wins"] == all_rows["losses"] == 1
    assert all_rows["days"] == 1 and all_rows["roi"] == pytest.approx(-.2)
    assert seventy["selected"] == eighty["selected"] == 1
    assert eighty["coverage"] == .5 and eighty["roi"] == pytest.approx(.6)
    assert ninety["selected"] == 0 and ninety["hit_rate"] is None
    text = json.dumps(target, allow_nan=False).casefold()
    assert "private" not in text and "olp-" not in text


def test_tied_lock_times_choose_lowest_proof_id_not_input_order_or_grade():
    a, b = sorted([lock(), lock(prediction="Private A")], key=lambda r: r["proof_id"])
    a["grade"] = "loss"
    for rows in ([a, b], [b, a]):
        assert audit(rows)["rows"][0]["losses"] == 1


@pytest.mark.parametrize("changes", [
    {"grade": "pending"}, {"grade": "postponed"}, {"grade": "half_win"},
    {"result_status": "loss"}, {"grade": "void", "manual_grade": "push"},
    {"graded_at_utc": "not a time"}, {"graded_at_utc": "2026-05-10T19:00:00Z"},
    {"graded_at_utc": "2026-06-02T00:00:00Z"},
])
def test_unresolved_first_never_replaced_with_later_win(changes):
    later = lock(prediction="Private A", locked_at_utc="2026-05-09T13:00:00Z")
    first = audit([later, lock(**changes)])["rows"][2]
    assert first["selected"] == first["unresolved"] == 1
    assert first["decided"] == 0 and first["roi"] is None


def test_explicit_void_and_staked_push_distinct():
    rows = [lock(grade="void"), lock(event="C vs D", grade="push"), lock(event="E vs F")]
    report = review_calibration(rows, now=NOW)
    assert report["scored"] == 1 and report["exclusions"] == {"unresolved": 2}
    first = report["target_audit"]["rows"][0]
    assert first["pushes"] == first["voids"] == first["decided"] == 1
    assert first["roi"] == pytest.approx(.6)


def test_duplicate_across_ledgers_quarantines_first_and_keeps_denominator():
    early = lock()
    later = lock(prediction="Private A", locked_at_utc="2026-05-09T13:00:00Z")
    for copy in (dict(early, grade="loss"), lock(ledger_type="client", market_type="moneyline", decimal_price=3)):
        target = audit([later, copy, early, lock(event="C vs D")], ledger="official")
        assert target["population"] == 2 and target["eligible"] == 1
        assert target["rows"][0]["coverage"] == .5


@pytest.mark.parametrize("change", [
    {"market_type": "parlay"}, {"kind": "chain"}, {"analysis_type": "multi_leg"},
    {"parlay_id": "ticket"}, {"leg_count": 3}, {"leg_ids": ["a", "b"]},
    {"ledger_type": "research"}, {"is_demo": True}, {"watch_only": True},
    {"model_probability_source": "market_baseline_only"},
])
def test_only_eligible_straight_locks_count(change):
    altered = dict(lock(event="C vs D"), model_probability=.97)
    report = audit([lock(**change), altered])
    assert report["population"] == report["eligible"] == 0
    assert all(row["coverage"] is None for row in report["rows"])


def test_short_proof_id_collision_quarantined_without_excluding_other_events(monkeypatch):
    from autonomous_betting_agent import local_calibration_review as review

    first, second = lock(), lock(event="C vs D")
    collided = {first["proof_hash"], second["proof_hash"]}
    monkeypatch.setattr(review, "proof_id_from_hash",
                        lambda digest: "OLP-COLLISION" if digest in collided else proof_id_from_hash(digest))
    first["proof_id"] = second["proof_id"] = "OLP-COLLISION"
    later = lock(prediction="Private A", locked_at_utc="2026-05-09T13:00:00Z")
    target = audit([first, later, second, lock(event="Other")])
    assert target["population"] == 3 and target["eligible"] == 1
    assert target["rows"][0]["coverage"] == pytest.approx(1 / 3)
