"""Synthetic boundary and reconciliation fixtures, never historical evidence."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import unicodedata

import pytest

from autonomous_betting_agent.soccer_packets import create_packet, review_packets, MAX_PACKET_BYTES

START = datetime(2026, 6, 15, 18, tzinfo=timezone.utc)
NOW = START - timedelta(hours=2)
LATER = START + timedelta(hours=3)
HEADER = "Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,ignored\n"
FINAL = "E0,15/06/2026,19:00,Équipe,North,2,2,D,unrelated\n"
PRICES = {"H": 2.0, "D": 3.4, "A": 4.0}


def csv(*rows):
    return (HEADER + "".join(rows)).encode("utf-8-sig")


def history(begin=7, count=50):
    return [f"E0,{START-timedelta(days=i):%d/%m/%Y},16:00,Équipe,North,2,1,H,private\n"
            for i in range(begin, begin + count)]


def create(files=None, **options):
    args = dict(league="E0", home="Équipe", away="North", kickoff=START.isoformat(),
                observed_at=NOW.isoformat(), bookmaker="Book", prices=PRICES, now=NOW)
    return create_packet([csv(*history())] if files is None else files, **{**args, **options})


def encode(p):
    return json.dumps(p, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def review(*packets, results=None, now=LATER):
    return review_packets(list(map(encode, packets)), csv(FINAL) if results is None else results, now=now)


def test_private_minimal_freeze_and_paired_review():
    rows = history()
    p = create([csv(*rows[:25]), csv(*rows[25:])])
    assert p == create([csv(*reversed(rows))])
    assert p["history_games"] == 50 and p["latest_history_date"] == "2026-06-08"
    assert p["model"] == create(prices={**PRICES, "H": 2.2})["model"]
    assert p["market"] == pytest.approx({k: (1/x)/sum(1/y for y in PRICES.values()) for k,x in PRICES.items()})
    assert "private" not in str(p) and "ignored" not in str(p) and "actual" not in p
    assert p["packet_sha256"] == hashlib.sha256(encode({k:v for k,v in p.items() if k!="packet_sha256"})).hexdigest()
    report = review(p)
    for r in (p, report):
        for flag in ("training_allowed", "promotion_allowed", "live_mutation_allowed", "independently_verified",
                     "authenticated_pre_event_commitment", "predictive_gain_proven"):
            assert r[flag] is False
    for name in ("market", "model"):
        assert report[name+"_brier"] == pytest.approx(sum((x-(k=="D"))**2 for k,x in p[name].items()))
        assert report[name+"_log_loss"] == pytest.approx(-math.log(p[name]["D"]))
    assert report["scored"] == 1 and report["rows"][0]["score"]["Time"] == START.isoformat()
    assert report["rows"][0]["score"]["FTHG"] == "2"


def test_cutoffs_and_duplicate_days():
    rows = history()
    assert create([csv(*rows, *history(2, 5), *history(366, 1))]) == create()
    assert create(observed_at=(NOW - timedelta(minutes=5)).isoformat())
    for extra in (history(0, 1)[0], history(-1, 1)[0], rows[0],
                  rows[0].replace("North", "East"), rows[0].replace("Équipe,North", "North,Équipe")):
        with pytest.raises(ValueError, match="history"):
            create([csv(*rows, extra)])
    with pytest.raises(ValueError, match="history"):
        create([csv(*rows[:-1])])


@pytest.mark.parametrize("args", [
    dict(observed_at=(NOW-timedelta(seconds=301)).isoformat()), dict(observed_at=START.isoformat()),
    dict(kickoff=NOW.isoformat()), dict(kickoff="2026-06-15T18:00"), dict(kickoff="2026-06-15T18:00:10Z"),
    dict(kickoff="2026-06-15T19:00+01:00"), dict(home="north"), dict(away="South"),
    dict(league="E1"), dict(bookmaker="market_average"), dict(bookmaker="Consensus-Average"),
    dict(bookmaker="best odds"), dict(bookmaker="=cmd"), dict(prices={"H":2.0, "A":3.0}),
    *[dict(prices={**PRICES, "D": x}) for x in ("3", None, True, float("nan"), float("inf"), 1, -1)],
])
def test_ineligible_claims_fail_closed(args):
    with pytest.raises(ValueError):
        create(**args)


@pytest.mark.parametrize("files", [[], [b""] * 6, [b"x"*2_000_001], [b"\xff"], [b"headers"],
                                      [HEADER.replace("ignored", "FTR").encode()], [csv(FINAL.replace("2,2", "1,2"))]])
def test_malformed_uploads(files):
    with pytest.raises(ValueError):
        create(files)


@pytest.mark.parametrize("key", ["model", "market", "captured_at", "history", "training_allowed",
                                 "market_snapshot", "version", "unknown"])
def test_modified_claim_rejected_even_if_digest_recomputed(key):
    p = create()
    if key == "history":
        p[key][0]["FTHG"] = "02.000"
        p["history_sha256"] = hashlib.sha256(encode(p[key])).hexdigest()
    elif key in ("model", "market"):
        p[key]["D"] = .9
    elif key == "market_snapshot":
        p[key]["outcomes"][0]["bookmaker"] = "Other"
    else:
        p[key] = True
    del p["packet_sha256"]
    p["packet_sha256"] = hashlib.sha256(encode(p)).hexdigest()
    with pytest.raises(ValueError, match="packet"):
        review(p)


@pytest.mark.parametrize("raw", [b"null", b'{"a":1,"a":2}', b"\xff", b"[" * 4000, b" "*(MAX_PACKET_BYTES+1)])
def test_bad_json(raw):
    with pytest.raises(ValueError, match="limit|packet"):
        review_packets([raw], csv(FINAL), now=LATER)


def test_conflicting_reports_or_results_cannot_add_a_win():
    p = create()
    opposite = create(away="Équipe", home="North", now=NOW+timedelta(seconds=5))
    mirrored = FINAL.replace("Équipe,North", "North,Équipe")
    for r in (review(p, opposite), review(p, results=csv(mirrored)), review(p, results=csv(FINAL, mirrored)),
              review(p, results=csv(FINAL, FINAL.replace("North", "East"))),
              review(p, create(bookmaker="Other")), review(p, results=csv(FINAL, FINAL.replace("2,2", "1,1")))):
        assert r["scored"] == 0 and r["excluded"] == 1 and r["unique_events"] == 1
        assert r["model_brier"] is None and r["rows"][0]["status"] == "conflict"


def test_first_observation_locked_independent_of_order_and_identical_duplicates():
    p = create()
    later = create(now=NOW+timedelta(minutes=1), prices={**PRICES, "D": 3.6})
    r = review(later, p, create(home=unicodedata.normalize("NFD","Équipe")), results=csv(FINAL, FINAL))
    assert r["scored"] == 1 and r["duplicates"] == 2 and r["submitted"] == 3
    assert r["market_log_loss"] == review(p)["market_log_loss"]
    assert r == review(p,p,later)
    shifted = create(kickoff=(START+timedelta(hours=1)).isoformat())
    assert review(later, shifted)["rows"][0]["status"] == "time_mismatch"


def test_premature_missing_and_mismatched_scores_are_explicit():
    p = create()
    r = review(p, results=csv(FINAL.replace("E0", "E1")))
    assert r["pending"] == 1 and r["scored"] == 0 and r["market_log_loss"] is None
    assert review(p, now=START+timedelta(seconds=5399))["rows"][0]["status"] == "too_early"
    assert review(p, results=csv(FINAL.replace("19:00", "18:00")))["rows"][0]["status"] == "time_mismatch"
    with pytest.raises(ValueError, match="packet"):
        review(p, now=NOW-timedelta(seconds=1))
    for bad in ("12:3", "2:30", "23:61", "25:00"):
        with pytest.raises(ValueError, match="results"):
            review(p, results=csv(FINAL.replace("19:00", bad)))
    for day in ("29/03/2026", "25/10/2026"):
        with pytest.raises(ValueError, match="results"):
            review(p, results=csv(FINAL.replace("15/06/2026,19:00", day+",01:30")))


def test_two_archive_order_source_and_missing_price_accounting():
    from autonomous_betting_agent.soccer_packets import compare_archive
    earlier = csv(*history())
    line = FINAL.rstrip().replace("unrelated", "excluded,2,3,4") + "\n"
    header = HEADER.rstrip() + ",B365H,B365D,B365A\n"
    later = (header+line+line+line.replace("15/06", "16/06").replace(",2,3,4", ",,3,4")).encode()
    report = compare_archive(earlier, later, now=LATER+timedelta(days=2))
    assert report["test_rows"] == 3 and report["summary"]["scored"] == 1
    assert {r["reason"] for r in report["exclusions"]} == {"duplicate_fixture", "invalid_or_conflicting_odds"}
    assert report["summary"]["market"]["hits"] == 0
    assert report["summary"]["interval_95"] is None
    assert report["historical_only"] and not report["quote_time_verified"] and not report["promotion_allowed"]
    assert "packet_sha256" not in report and "private" not in str(report) and "unrelated" not in str(report)
    for bad in (later, earlier, earlier.replace(b"E0", b"E1")):
        with pytest.raises(ValueError):
            compare_archive(bad, later, now=LATER)
    with pytest.raises(ValueError):
        compare_archive(earlier, later, now=LATER)


def test_paired_bootstrap_preserves_whole_dates_and_observation_weights():
    from autonomous_betting_agent.soccer_comparison import paired_scores
    import numpy as np
    market = {"H": .3, "D": .3, "A": .4}
    model = {"H": .4, "D": .3, "A": .3}
    rows = [dict(actual="H" if day % 2 else "A", date=day, market=market, model=model)
            for day in range(20) for _ in range(7 if day % 2 else 3)]
    s = paired_scores(rows, block="date")
    assert s["scored"] == 100 and s["day_count"] == 20
    assert s["model"]["accuracy"] == .7 and s["model"]["ece10"] == pytest.approx(.3)
    assert s["model_minus_market"]["brier"] == pytest.approx(-.08)
    assert s == paired_scores(rows[::-1], block="date")
    days = np.random.default_rng(235).integers(0, 20, (10_000, 20))
    wins = (days % 2).sum(axis=1)
    losses = 20 - wins
    expected = .2 * (3*losses-7*wins)/(3*losses+7*wins)
    assert s["interval_95"]["brier"] == pytest.approx(np.quantile(expected, [.025, .975]))
    assert paired_scores(rows[:-1], block="date")["interval_95"] is None
    assert paired_scores([dict(r, date=0) for r in rows], block="date")["interval_95"] is None
    with pytest.raises(ValueError, match="invalid_distribution"):
        paired_scores([dict(rows[0], model={**model, "D": 0.0})], block="date")
