"""Reference calculations and admission boundaries for sequential analysis."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from itertools import permutations
import json

import pytest

from autonomous_betting_agent import chain_notes, multi_leg_report
from autonomous_betting_agent.chain_analysis import (
    analyze_chain, chain_performance, chain_plan, chain_summary, step_digest,
)
from autonomous_betting_agent.combo_recommendation_guard import combo_guard_items
from autonomous_betting_agent.parlay_engine import selection_key


NOW = datetime(2026, 7, 4, tzinfo=timezone.utc)


def moment(h):
    return NOW + timedelta(hours=h)


def leg(i, p=.6, decision=0, **changes):
    return {
        "event": f"A{i} vs B{i}", "selection": f"A{i}", "sport": "MLB",
        "market_type": "moneyline", "book": "Book", "decimal_price": 2.0,
        "provider": "Feed", "provider_event_id": f"E{i}", "provider_verified": True,
        "event_start_utc": moment(4 * i + 1).isoformat(),
        "expected_settlement_utc": moment(4 * i + 3).isoformat(),
        "prediction_id": f"prediction-{i}", "decision_at_utc": moment(decision).isoformat(),
        "prediction_timestamp": moment(decision).isoformat(), "price_timestamp": moment(decision).isoformat(),
        "model_probability": p, "probability_lower": p - .02, "probability_upper": p + .02,
        "independence_confirmed": True, "independence_basis": "fixture assumption",
        **changes,
    }


def result(row, when=3, grade="WIN", **changes):
    return {
        "prediction_id": row["prediction_id"], "step_digest": step_digest(row),
        "settled_at_utc": moment(when).isoformat(), "grade": grade,
        "settlement_method": "provider", "result_source_name": "Feed",
        "independently_verified": True, **changes,
    }


def test_flat_paper_sequence_and_all_permutations():
    rows = [leg(0, .7), leg(1, .55), leg(2, .6)]
    original = deepcopy(rows)
    review = analyze_chain(rows, now=NOW)
    for ordered in permutations(rows):
        assert analyze_chain(ordered, now=NOW) == review
    assert rows == original
    assert review["version"] and not review["actionable"] and review["status"] == "RESEARCH"
    assert review["survival_probability"] == pytest.approx(.7 * .55 * .6)
    assert review["failure_probability"] == pytest.approx(1 - .7 * .55 * .6)
    assert review["survival_bounds"] == pytest.approx((.68 * .53 * .58, .72 * .57 * .62))
    assert review["weakest_leg"] == 2 and review["survival_without_weakest"] == pytest.approx(.42)
    assert [step["review_current"] for step in review["steps"]] == [True, False, False]
    assert review["steps"][1]["survival_probability"] == pytest.approx(.385)
    assert review["singles_expected_profit_units"] == pytest.approx(.7)
    assert review["chain_expected_profit_units"] == pytest.approx(.4 + .7 * .1 + .7 * .55 * .2)
    assert review["potential_drawdown_units"] == 1


@pytest.mark.parametrize(("changes", "reason"), [
    ({"event_start_utc": None}, "missing_start"),
    ({"event_start_utc": moment(3).isoformat()}, "overlap"),
    ({"provider_event_id": "E0"}, "repeat_event"),
    ({"event": "A0 vs B0"}, "repeat_event"),
    ({"event": "B0 vs Z"}, "unknown_dependence"),
    ({"independence_confirmed": False}, "unknown_dependence"),
    ({"independence_basis": ""}, "unknown_dependence"),
    ({"correlation_warning": "injury"}, "unknown_dependence"),
    ({"price_timestamp": moment(-1).isoformat()}, "single_rejected"),
    ({"decimal_price": 1.4}, "single_rejected"),
    ({"model_probability": "1%", "confidence": "strong"}, "nonpositive_conditional_ev"),
    ({"model_probability": None, "confidence": .95}, "missing_forecast"),
    ({"prediction_timestamp": moment(1).isoformat()}, "refresh_required"),
])
def test_cannot_promote_invalid_step(changes, reason):
    report = analyze_chain([leg(0), leg(1, **changes)], now=NOW)
    assert report["status"] == "NO BET" and reason in report["reasons"]
    assert report["survival_probability"] is report["chain_expected_profit_units"] is None
    assert not any(step["review_current"] for step in report["steps"])


def test_unknown_window_or_uncertainty_is_not_invented():
    review = analyze_chain([leg(0, expected_settlement_utc=None), leg(1)], now=NOW)
    assert "missing_settlement_window" in review["reasons"]
    assert analyze_chain([leg(0, probability_lower=None), leg(1)], now=NOW)["survival_bounds"] is None
    assert analyze_chain([], now=NOW)["status"] == "NO BET"
    with pytest.raises(ValueError):
        analyze_chain([], now=NOW.replace(tzinfo=None))


def test_validated_conditional_is_bound_to_prefix_without_independence_or_removal_assumption():
    first = leg(0, .75)
    second = leg(1, .6, event="B0 vs A1", conditional_on=[selection_key(first)],
                 conditional_probability=.68, conditional_model_version="fixture_v1",
                 conditional_model_validated=True, conditional_probability_lower=.65,
                 conditional_probability_upper=.7)
    report = analyze_chain([second, first], now=NOW)
    assert report["survival_probability"] == pytest.approx(.75 * .68)
    assert report["chain_expected_profit_units"] == pytest.approx(.5 + .75 * .36)
    assert report["survival_without_weakest"] is None
    for changes, reason in [
        (dict(conditional_on=[]), "unknown_dependence"),
        (dict(conditional_model_validated=False), "unknown_dependence"),
        (dict(conditional_probability=.95), "incoherent_model"),
        (dict(conditional_probability=.49), "nonpositive_conditional_ev"),
    ]:
        assert reason in analyze_chain([first, dict(second, **changes)], now=NOW)["reasons"]


def test_refresh_and_verified_earlier_settlement_required_before_next_step():
    first, second = leg(0), leg(1, decision=4)
    review = analyze_chain([first, second], now=moment(4), settlements=[result(first)])
    assert [s["review_current"] for s in review["steps"]] == [False, True]
    assert review["survival_probability"] == .6  # remaining risk, not hindsight P(first wins)
    for field in ("prediction_timestamp", "price_timestamp"):
        stale = dict(second, **{field: moment(3).isoformat()})
        assert "refresh_required" in analyze_chain([first, stale], now=moment(4),
                                                    settlements=[result(first)])["reasons"]
    good = result(first)
    for bad in ([dict(good, independently_verified=False)], [dict(good, manual_grade="win")],
                [dict(good, settlement_method="owner_manual")], [dict(good, result_status="loss")],
                [result(first, when=1)], [result(first, when=6)],
                [dict(good, step_digest="corrupt")], [good, good], []):
        report = analyze_chain([first, second], now=moment(4), settlements=bad)
        assert report["status"] == "NO BET" and not report["steps"][1]["review_current"]


@pytest.mark.parametrize("grade", ["LOSS", "PUSH", "VOID", "CANCELLED"])
def test_nonwins_stop_chain_even_when_later_prices_expire(grade):
    first, second = leg(0), leg(1)
    report = analyze_chain([first, second], now=moment(9), settlements=[result(first, grade=grade)])
    assert report["status"] == "STOP" and not report["steps"][1]["review_current"]
    assert report["realized_profit_units"] == (-1 if grade == "LOSS" else 0)
    assert report["survival_probability"] is None
    assert analyze_chain([first, second], now=moment(9), settlements=[
        result(first, grade=grade), result(second, when=7)])["status"] == "NO BET"


def test_history_uses_frozen_sequences_excludes_duplicate_events_and_rejects_hindsight():
    first, second = leg(0), leg(1, decision=4)
    plan = chain_plan([first, leg(1)], now=NOW)
    record = {"plan": plan, "rows": [first, second], "settlements": [result(first), result(second, 7)]}
    report = chain_performance([json.loads(json.dumps(record))], now=moment(8))
    assert report["completed"] == 1 and report["profit_units"] == 2
    assert report["roi"] == 1 and report["paper_only"] and not report["promotion_allowed"]
    duplicate = chain_performance([record, record], now=moment(8))
    assert duplicate["exclusions"] == {"repeat_event": 2} and duplicate["win_rate"] is None
    changed = dict(record, rows=[first, dict(second, selection="B1")])
    assert chain_performance([changed], now=moment(8))["exclusions"] == {"invalid_plan": 1}
    lost = dict(record, settlements=[result(first, grade="LOSS")])
    stopped = chain_performance([lost], now=moment(8))
    assert stopped["lost"] == 1 and stopped["staked_units"] == 1 and stopped["roi"] == -1
    with pytest.raises(ValueError):
        chain_plan([first, second], now=moment(2))


def test_bilingual_summary_shows_all_legs_and_explicit_risk():
    rows = [leg(0), leg(1), leg(2)]
    en = " ".join(chain_summary(rows, now=NOW))
    es = " ".join(chain_summary(rows, "es-MX", now=NOW))
    for token in ("A0 vs B0", "A1 vs B1", "A2 vs B2", "21.6%", "78.4%"):
        assert token in en and token in es
    assert "Prices can change" in en and "momios pueden cambiar" in es and "Moneyline" not in es
    assert "SIN APUESTA" in chain_summary([], "es", now=NOW)[0]


def test_legacy_notes_cannot_republish_injected_advice_or_override_model():
    now = datetime.now(timezone.utc)
    row = dict(leg(0), event_start_utc=(now + timedelta(hours=1)).isoformat(),
               price_timestamp=now.isoformat(), chain_notes="Injected decision", confidence="LOW")
    assert chain_notes.classify(row) == chain_notes.ANCHOR
    assert "Injected" not in str(chain_notes.notes(row))
    assert chain_notes.chain_score(dict(row, confidence="HIGH", model_probability="1%"))["probability"] == .01
    assert chain_notes.classify(dict(row, weather_dependency=True)) == chain_notes.DO_NOT_COMBINE
    assert combo_guard_items([row], "es-MX") == multi_leg_report.format_items([row], "es", 3)
