"""Offline straight-selection targets. All fixtures here are synthetic."""
from dataclasses import replace
import json
import math

import pytest

from autonomous_betting_agent.hit_rate_audit import Pick, audit_picks, soccer_audits
from autonomous_betting_agent.soccer_packets import compare_archive
from tests.test_soccer_packets import create, csv, FINAL, HEADER, history, review


def test_nested_inclusive_cutoffs_keep_exclusions_and_uncertain_decisions_visible():
    picks = [Pick(i, f"2025-06-0{i+1}", p, 1.25, status) for i,(p,status) in enumerate([
        (.69999999, "loss"), (.7, "win"), (.70, "push"), (.8, "void"), (.80, "loss"),
        (.9, "win"), (.9, "unresolved"), (.01, "win"),
    ])]
    report = audit_picks(picks, population=10)
    assert report == audit_picks(reversed(picks), population=10)
    assert report["research_only"] and not report["promotion_allowed"]
    assert report["population"] == 10 and report["eligible"] == 8
    all_rows, low, med, high = report["rows"]
    assert [r["selected"] for r in report["rows"]] == [8, 6, 4, 2]
    assert all_rows["decided"] == 5 and all_rows["wins"] == 3
    assert low["coverage"] == .6 and low["days"] == low["decided"] == 3
    assert low["hit_rate"] == pytest.approx(2/3)
    assert low["voids"] == low["pushes"] == low["unresolved"] == 1
    assert low["roi"] == -.125
    assert med["hit_rate"] == .5 and med["roi"] == -.375
    assert high["lower"] == pytest.approx(.2065,abs=.0001) and high["upper"] == 1
    assert high["hit_rate"] == 1 and high["unresolved"] == 1
    json.dumps(report, allow_nan=False)


def test_high_hit_rate_can_lose_money_even_with_no_missing_outcomes():
    rows = [Pick(i, "2026-06-14", .84, 1.15, "win" if i < 8 else "loss") for i in range(10)]
    report = audit_picks(rows, population=200)
    band = report["rows"][2]
    assert band["hit_rate"] == .8 and band["coverage"] == .05
    assert band["mean_odds"] == 1.15 and band["roi"] == -.08 and band["days"] == 1
    empty = report["rows"][3]
    assert empty["coverage"] == 0 and empty["selected"] == 0
    assert empty["hit_rate"] is empty["lower"] is empty["upper"] is empty["roi"] is None


def test_actual_payouts_are_not_mean_price_times_win_rate():
    rows = [Pick(1,"2025-01-01",.71,1.14,"win"), Pick(2,"2025-01-02",.74,3.0,"loss")]
    band = audit_picks(rows,population=2)["rows"][1]
    assert band["mean_odds"] == 2.07 and band["roi"] == -.43
    assert audit_picks([], population=0)["rows"][0]["coverage"] is None


@pytest.mark.parametrize("field,value", [
    ("probability", 70), ("probability", math.nan), ("probability", True), ("probability", 0),
    ("probability", 1), ("day", "2025-02-29"), ("result", "won?"), ("odds", math.inf),
    ("odds", .99), ("odds", "1.5"), ("odds", True), ("event", None),
])
def test_malformed_and_duplicate_decisions_fail_closed(field,value):
    row = Pick(1,"2025-01-01",.71,1.14,"win")
    with pytest.raises(ValueError):
        audit_picks([replace(row, **{field:value})], population=1)
    with pytest.raises(ValueError):
        audit_picks([row, replace(row, result="loss")], population=2)
    with pytest.raises(ValueError):
        audit_picks([row], population=0)


def fixture(model=(.8,.1,.1), odds=(1.28,6.,11.), **changes):
    inv = [1/o for o in odds]
    market = [v/sum(inv) for v in inv]
    return {**dict(league="T", date="2025-01-01", home_team="East", away_team="West", actual="H",
                   model=dict(zip("HDA", model)), odds=dict(zip("HDA", odds)), market=dict(zip("HDA", market))),
            **changes}


def test_same_book_agreement_uses_both_probabilities_and_exact_payout():
    result = soccer_audits([fixture()], population=2)
    assert result["model"]["rows"][2]["selected"] == 1
    assert result["market"]["rows"][2]["selected"] == 0
    dual = result["agreement_value"]["rows"]
    assert dual[1]["selected"] == 1 and dual[1]["roi"] == .28
    assert dual[1]["coverage"] == .5 and dual[2]["selected"] == 0
    for odds in [(1.25, 6., 11.),(1.2, 8., 10.),(9.,6.,1.25)]:
        assert soccer_audits([fixture(odds=odds)], population=1)["agreement_value"]["eligible"] == 0


def test_changing_outcome_cannot_change_threshold_or_direction():
    rows = [fixture(actual=k, date=f"2025-02-0{i}") for i, k in enumerate(["H","A","D",None],1)]
    for result in soccer_audits(rows,population=5).values():
        band=result["rows"][1]
        assert band["selected"] == 4 and band["decided"] == 3 and band["unresolved"] == 1
        assert band["wins"] == 1 and band["days"] == 3
    with pytest.raises(ValueError,match="duplicate_event"):
        soccer_audits([fixture(),fixture(home_team="West",away_team="east")],population=2)


def test_malformed_distribution_or_substituted_price_fails_closed():
    for row in [fixture(model=(.8,.1,.11)),fixture(model=(.8,0.,.2)),fixture(actual="X"),
                fixture(market={"H":.8,"D":.1,"A":.1})]:
        with pytest.raises(ValueError):
            soccer_audits([row],population=1)


def test_reconciliation_keeps_pending_and_conflicting_grades_in_population():
    p = create()
    for results in [csv(FINAL.replace("E0","E1")),csv(FINAL, FINAL.replace("2,2","3,3"))]:
        r = review(p,p,results=results)
        for key in ("model","market"):
            stats=r["target_audits"][key]
            assert stats["population"] == 1 and stats["rows"][0]["unresolved"] == 1
            assert stats["rows"][0]["roi"] is None
    r = review(p,create(bookmaker="Second"))
    assert r["target_audits"]["model"]["eligible"] == 0
    assert r["target_audits"]["model"]["population"] == 1


def test_replay_denominator_preserves_missing_prices_and_collapses_duplicates():
    hdr=HEADER.rstrip()+",B365H,B365D,B365A\n"
    line=FINAL.rstrip()+",1.2,7,14\n"
    data=(hdr+line+line+line.replace("15/06","16/06").replace(",7,",",,")).encode()
    result=compare_archive(csv(*history()),data)
    group=result["target_audits"]["market"]
    assert group["population"] == 2 and group["eligible"] == 1
    assert group["rows"][1]["coverage"] == .5 and group["rows"][1]["losses"] == 1
    assert result["summary"]["scored"] == 1
