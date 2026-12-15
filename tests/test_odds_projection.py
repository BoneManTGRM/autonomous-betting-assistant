"""Offline contract tests from synthetic, validated ABA Odds inputs."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from autonomous_betting_agent.aba_odds import compare_odds
from autonomous_betting_agent.odds_projection import project_events


NOW = datetime(2026, 8, 15, 18, tzinfo=timezone.utc)
START = NOW + timedelta(hours=1)
STAMP = "2026-08-15T12:57:45-05:00"


def market(kind="h2h", prices=(1.6, 2.4, 3.8), *, points=(), stamp=STAMP):
    names = ("Over", "Under") if kind == "totals" else ("North", "South", "Draw")
    outcomes = []
    for i, price in enumerate(prices):
        side = {"name": names[i % len(names)], "price": price}
        if points:
            side["point"] = points[i]
        outcomes.append(side)
    result = {"key": kind, "outcomes": outcomes}
    if stamp:
        result["last_update"] = stamp
    return result


def book(*markets, key="Book_One", title="Book One"):
    return {"key": key, "title": title, "markets": list(markets)}


def event(*books, sport="soccer_cup", key="game", start=START):
    return {"id": key, "sport_key": sport, "sport_title": "Cup",
            "commence_time": start.isoformat(), "home_team": "North", "away_team": "South",
            "bookmakers": list(books)}


def compare(*events):
    return compare_odds(json.dumps(events).encode(), "odds_json", now=NOW)


def test_exact_per_book_prices_draw_and_clocks_without_results_or_consensus():
    other = book(market(prices=(1.9, 2.2, 3.7), stamp="2026-08-15T17:59:02.100000Z"),
                 key="second", title="Second")
    report = compare(event(other, book(market())))
    report["events"][0].update(result="home", comment="private")
    original = deepcopy(report)
    listed, = project_events(report, "soccer_cup")
    assert report == original
    first, second = listed.pop("bookmakers")
    assert listed == {
        "id": "game", "sport_key": "soccer_cup", "sport_title": "Cup",
        "home_team": "North", "away_team": "South", "commence_time": "2026-08-15T19:00:00Z",
        "source": "aba_odds_v1", "research_only": True, "actionable": False,
    }
    assert first == {
        "key": "bookone", "title": "Book One", "last_update": "2026-08-15T17:57:45Z",
        "markets": [{"key": "h2h", "last_update": "2026-08-15T17:57:45Z",
                     "outcomes": [{"name": "North", "price": 1.6}, {"name": "South", "price": 2.4},
                                  {"name": "Draw", "price": 3.8}]}],
    }
    assert second["last_update"] == second["markets"][0]["last_update"] == "2026-08-15T17:59:02.100000Z"
    assert [side["price"] for side in second["markets"][0]["outcomes"]] == [1.9, 2.2, 3.7]
    filtered, = project_events(report, "soccer_cup", bookmakers=("second",))
    assert filtered["bookmakers"] == [second]


def test_multiple_lines_grouped_by_market_already_signed_and_undated_clocks_never_inherited():
    spreads = market("spreads", (1.75, 2.2), points=(-1.5, 1.5))
    totals = market("totals", (2.1, 1.8, 1.8, 2), points=(3, 3, 2.5, 2.5), stamp=None)
    report = compare(event(book(totals, spreads)))
    assert project_events(report, "soccer_cup") == []
    meta, = project_events(report, "soccer_cup", events_only=True)
    assert meta["id"] == "game" and "bookmakers" not in meta and "markets" not in meta
    result = project_events(report, "soccer_cup", markets=("totals", "spreads"))
    one, = result[0]["bookmakers"]
    assert "last_update" not in one
    handicaps, goals = one["markets"]
    assert handicaps["last_update"] == "2026-08-15T17:57:45Z"
    assert handicaps["outcomes"] == [
        {"name": "North", "price": 1.75, "point": -1.5},
        {"name": "South", "price": 2.2, "point": 1.5},
    ]
    assert goals == {"key": "totals", "outcomes": [
        {"name": "Over", "price": 1.8, "point": 2.5},
        {"name": "Under", "price": 2, "point": 2.5},
        {"name": "Over", "price": 2.1, "point": 3},
        {"name": "Under", "price": 1.8, "point": 3},
    ]}
    report["events"][0]["markets"].reverse()
    assert result == project_events(report, "soccer_cup", markets=("spreads", "totals"))


def test_different_market_instants_no_false_common_clock_and_lossy_formats_are_opt_in():
    h2h = market(prices=(1.32, 3.005, 2))
    total = market("totals", (1.91, 2.22), points=(2, 2), stamp="2026-08-15T17:58:11.123Z")
    report = compare(event(book(h2h, total)))
    listed, = project_events(report, "soccer_cup", markets=("totals", "h2h"),
                             date_format="unix", odds_format="american")
    assert listed["commence_time"] == int(START.timestamp())
    one, = listed["bookmakers"]
    assert "last_update" not in one
    first, second = one["markets"]
    assert first["last_update"] == int(NOW.timestamp()) - 135
    assert second["last_update"] == int(NOW.timestamp()) - 109
    assert [o["price"] for o in first["outcomes"]] == [-313, 201, 100]  # -312.5, 200.5, 100
    assert [o["price"] for o in second["outcomes"]] == [-110, 122]
    assert project_events(report, "soccer_cup")[0]["bookmakers"][0]["markets"][0]["outcomes"][1]["price"] == 3.005


def test_exact_filters_inclusive_times_and_stable_order():
    home = book(market(prices=(1.8, 2.1)))
    later = START + timedelta(minutes=1)
    report = compare(event(home, key="b", sport="basketball", start=later),
                     event(home, key="c", sport="tennis"), event(home, key="a", sport="basketball"))
    report["events"].reverse()
    offset = timezone(timedelta(hours=-5))
    for events_only in (False, True):
        options = dict(events_only=events_only, commence_from=START.astimezone(offset), commence_to=later)
        assert [r["id"] for r in project_events(report, "basketball", **options)] == ["a", "b"]
        assert [r["id"] for r in project_events(report, "basketball", **options, event_ids=("b", "c"))] == ["b"]
        assert project_events(report, "basketball", events_only=events_only, commence_to=NOW) == []
        assert project_events(report, "basketball", events_only=events_only, commence_from=later + timedelta(seconds=1)) == []
    assert project_events(report, "soccer") == []
    assert project_events(report, "tennis", bookmakers=("Book_One",)) == []
    assert [r["id"] for r in project_events(report, "upcoming")] == ["a", "c", "b"]


def test_upcoming_limit_applies_after_book_and_market_filters():
    rows = [
        event(book(market(), key="other", title="Other"), key="early"),
        event(book(market("totals", (1.8, 2), points=(3, 3))), key="only_totals", sport="basketball"),
    ]
    rows += [event(book(market()), key=str(i), start=START + timedelta(minutes=i)) for i in range(10, 0, -1)]
    projected = project_events(compare(*rows), "upcoming", bookmakers=("bookone",))
    assert [item["id"] for item in projected] == list("12345678")


def test_historical_results_never_listed():
    archive = (b"Div,Date,Time,HomeTeam,AwayTeam,FTR,B365H,B365D,B365A\n"
               b"E0,02/02/2026,14:00,North,South,H,2,3,4\n")
    report = compare_odds(archive, "football_data", now=NOW)
    sport = report["events"][0]["sport_key"]
    assert project_events(report, sport) == project_events(report, "upcoming") == []
    assert project_events(report, sport, events_only=True) == []


@pytest.mark.parametrize("kwargs", [
    {"odds_format": "fractional"}, {"date_format": "local"},
    {"commence_from": START.replace(tzinfo=None)}, {"commence_to": NOW, "commence_from": START},
])
def test_invalid_options_rejected(kwargs):
    with pytest.raises(ValueError):
        project_events({"events": []}, "tennis", **kwargs)
