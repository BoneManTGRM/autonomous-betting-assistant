"""Public API and end-to-end research boundaries. All inputs here are synthetic."""
from datetime import datetime, timedelta, timezone
from itertools import permutations
import json

import pytest

from autonomous_betting_agent.aba_odds import compare_odds, export_csv
from autonomous_betting_agent.fresh_odds_slate_builder import normalize_the_odds_api_events
from autonomous_betting_agent.market_optimizer_preview import build_market_optimizer_preview, parse_csv_text
from autonomous_betting_agent.odds_import import CSV_HEADER

NOW = datetime(2026, 8, 18, 12, tzinfo=timezone.utc)
STAMP = "2026-08-18T11:55Z"
START = "2026-08-18T12:07Z"


def book(name="One", prices=(1.8, 2.1), *, stamp=STAMP, kind="h2h", point=None):
    sides = ("Over", "Under") if kind == "totals" else ("North", "South", "Draw")
    outcomes = [dict(name=s, price=p) for s, p in zip(sides, prices)]
    if point is not None:
        outcomes[0]["point"] = point
        outcomes[1]["point"] = -point if kind == "spreads" else point
    source = dict(key=name.lower(), title=name, markets=[dict(key=kind, outcomes=outcomes)])
    if stamp:
        source["last_update"] = stamp
    return source


def event(*books, **kwargs):
    return dict(id="fixture", home_team="North", away_team="South", sport_title="Test League",
                sport_key="basketball", commence_time=START, bookmakers=list(books)) | kwargs


def compare(*books, **kwargs):
    return compare_odds(json.dumps([event(*books, **kwargs)]).encode(), "odds_json", now=NOW)


def only_market(report):
    fixture, = report["events"]
    market, = fixture["markets"]
    return market


def test_margin_removed_inside_each_book_before_consensus_and_price_shopping():
    a, b = book("Alpha", (1.5, 2.5)), book("Bravo", (1.8, 2), stamp="2026-08-18T11:46Z")
    results = [compare(*order) for order in permutations([a, b, a])]
    assert results[0] == results[1] == results[2] == compare(a, b)
    market = only_market(results[0])
    assert market["book_count"] == 2
    home, away = market["outcomes"]
    assert (home["best_book"], home["best_price"]) == ("Bravo", 1.8)
    assert (away["best_book"], away["best_price"]) == ("Alpha", 2.5)
    assert home["market_probability"] == pytest.approx((2.5 / 4 + 2 / 3.8) / 2)
    assert home["implied_probability"] == pytest.approx(1 / 1.8)
    assert home["fair_market_odds"] == pytest.approx(1 / (1 - away["market_probability"]))
    assert market["books"][0]["overround"] == pytest.approx(1 / 1.5 + 1 / 2.5 - 1)
    assert home["expires_at"] == market["expires_at"] == "2026-08-18T12:01:00+00:00"
    assert away["expires_at"] == "2026-08-18T12:07:00+00:00"  # starts before the age limit


@pytest.mark.parametrize("stamp,reason", [
    ("2026-08-18T11:45Z", "expired"), ("2026-08-18T12:00:01Z", "future_time"),
])
def test_market_update_supersedes_enclosing_clock(stamp, reason):
    source = book()
    source["markets"][0]["last_update"] = stamp
    result = compare(source)
    assert not result["events"] and result["exclusions"][reason] == 1
    assert all(r["odds_timestamp"] == stamp for r in normalize_the_odds_api_events([event(source)]))


def test_no_fallback_to_withdrawn_price_or_partial_observation():
    newer = book(stamp="2026-08-18T11:56Z")
    newer["markets"][0].update(status="suspended", outcomes=[])
    assert compare(book(), newer)["exclusions"] == {"superseded": 1, "no_market": 1, "unavailable": 1}
    partial = book(prices=(2,), stamp="2026-08-18T11:57Z")
    assert compare(book(), partial)["exclusions"]["incomplete"] == 1
    assert not compare(book(), book(prices=(2, 3)))["events"]
    assert not compare(book(), book(stamp=None))["events"]


def test_untimed_unverified_and_expired_never_become_fresh_by_reupload():
    unknown = book("Unstamped", (5, 6), stamp=None)
    item = only_market(compare(unknown))
    assert item["timing"] == "undated"
    assert all(q["observed_at"] is q["expires_at"] is None for q in item["outcomes"])
    assert only_market(compare(unknown, book())) == only_market(compare(book()))
    assert compare(unknown, book())["exclusions"] == {"undated_ignored": 1}
    assert compare(book(), commence_time=NOW.isoformat())["exclusions"] == {"started": 1}
    assert not compare(book(), status="postponed")["events"]


def test_exact_spread_prices_and_movement_never_join_opposite_books():
    old = book(kind="spreads", point=-3.5)
    current = book(kind="spreads", point=-4, stamp="2026-08-18T12:00Z")
    lone = book("Other", kind="spreads", point=-3.5)
    lone["markets"][0]["outcomes"].pop()
    report = compare(lone, current, old)
    market = only_market(report)
    assert market["line"] == -4 and market["conditional_on_no_push"]
    assert [r["point"] for r in market["outcomes"]] == [-4, 4]
    assert report["exclusions"] == {"superseded": 1, "incomplete": 1}
    assert [float(r["line"]) for r in parse_csv_text(export_csv(report).decode())] == [-4, 4]
    assert not compare(book(kind="spreads", point=.25))["events"]


def test_totals_and_soccer_draw_contracts():
    totals = compare(book(kind="totals", point=2.5), book("Two", kind="totals", point=3.5))
    assert [m["line"] for m in totals["events"][0]["markets"]] == [2.5, 3.5]
    assert not compare(book(), sport_key="soccer_cup")["events"]
    m = only_market(compare(book(), book("Other", (3, 2.5, 3.2)), sport_key="soccer_cup"))
    assert m["book_count"] == 1 and m["outcomes"][2]["name"] == "Draw"
    assert sum(q["market_probability"] for q in m["outcomes"]) == pytest.approx(1)


def test_alias_duplicate_exposure_and_exchange_protection():
    assert only_market(compare(book("Betfair Exchange"), book()))["book_count"] == 1
    assert not compare(book(), book("Other") | {"title": "O-ne"})["events"]
    events = [event(book()), event(book(), id="two", home_team="South", away_team="North")]
    with pytest.raises(ValueError, match="duplicate_event"):
        compare_odds(json.dumps(events).encode(), "odds_json", now=NOW)


def test_archive_never_exposes_results_and_never_implies_an_observation_time():
    data = (b"Div,Date,Time,HomeTeam,AwayTeam,FTR,B365H,B365D,B365A\n"
            b"E0,02/02/2026,14:00,North,South,H,2,3,4\n")
    report = compare_odds(data, "football_data", now=NOW)
    assert only_market(report)["timing"] == "historical"
    assert "FTR" not in json.dumps(report) and not report["actionable"]
    assert not compare_odds(data, "football_data", now=NOW.replace(year=2025))["events"]


def test_real_time_csv_roundtrip_market_baseline_is_never_a_prediction():
    now = datetime.now(timezone.utc)
    start = (now + timedelta(days=1)).isoformat()
    data = CSV_HEADER + "".join(
        f"fixture,basketball,Test League,{start},North,South,{b},h2h,{team},,{price},{now.isoformat()}\n"
        for b, prices in (("Alpha", (1.01, 30)), ("Beta", (2.3, 1.5)))
        for team, price in zip(("North", "South"), prices))
    report = compare_odds(data.encode(), "quotes_csv")
    assert report["research_only"] and not report["actionable"]
    assert only_market(report)["timing"] == "recent"
    rows = parse_csv_text(export_csv(report).decode())
    assert len(rows) == 2 and all(r["market_probability"] and r["watch_only"] == "True" for r in rows)
    preview = build_market_optimizer_preview(market_rows=rows)
    assert preview["playable_count"] == 0 and preview["best_single"] is None
    assert all(r["model_probability"] is None and r["suggested_stake_units"] == 0
               for r in preview["market_hunter_rows"])


def test_no_implicit_timezone_or_remote_source():
    with pytest.raises(ValueError, match="timezone_required"):
        compare_odds(b"[]", "odds_json", now=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="unsupported_format"):
        compare_odds(b"[]", "remote")
