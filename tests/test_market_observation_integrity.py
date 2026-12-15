"""Offline provider snapshots and exact reconstruction of the observed baseline."""
from datetime import datetime, timedelta, timezone
from itertools import permutations
import json

import pytest

from autonomous_betting_agent import live_odds as feed

CLOCK = datetime(2030, 3, 25, 12, tzinfo=timezone.utc)


def stamp(seconds):
    return (CLOCK + timedelta(seconds=seconds)).isoformat()


def market(kind, when, *quotes, **fields):
    return {"key": kind, "last_update": stamp(when), "outcomes": [
        {"name": name, "price": price, **({"point": line[0]} if line else {})}
        for name, price, *line in quotes
    ], **fields}


def book(key, *markets):
    return {"key": key, "title": "Book " + key, "markets": list(markets)}


def event(*books):
    return {"id": "fixture", "sport_key": "test_feed", "home_team": "Home", "away_team": "Away",
            "commence_time": stamp(3600), "bookmakers": list(books)}


def prices(when=-60, home_price=2.0):
    return market("h2h", when, ("Home", home_price), ("Away", 1.8))


def fixture(*books):
    return feed.summarize_event(event(*books), now=CLOCK)


def record(item):
    return {
        "event_id": "fixture", "sport_key": "test_feed", "home_team": "Home", "away_team": "Away",
        "event_start_utc": stamp(3600), "prediction_timestamp": stamp(-1),
        "market_type": item.market, "line_point": item.point, "prediction": item.name,
        "decimal_price": item.best_price, "bookmaker": item.best_bookmaker,
        "price_timestamp": item.price_timestamp, "baseline_probability": item.normalized_probability,
        "baseline_timestamp": item.baseline_timestamp, "baseline_components_json": item.baseline_components_json,
    }


def test_consensus_preserves_every_matching_book_exact_line_side_and_time():
    a = book("A", market("spreads", -40, ("Away", 2.1, 1.5), ("Home", 1.9, -1.5),
                         ("Home", 2.6, -2.5), ("Away", 1.4, 2.5)))
    b = book("B", market("spreads", -80, ("Home", 1.75, -1.5), ("Away", 2.25, 1.5)))
    baseline = fixture(a, b)
    for outcome in baseline.outcomes:
        assert not feed.baseline_issues(record(outcome), CLOCK)
        assert outcome.baseline_components_json == next(
            x.baseline_components_json for x in fixture(b, a, a).outcomes if x.name == outcome.name)
    away = next(o for o in baseline.outcomes if o.point == 1.5)
    receipt = json.loads(away.baseline_components_json)
    assert receipt["selections"] == [{"selection": "Home", "line": -1.5}, {"selection": "Away", "line": 1.5}]
    assert [b["decimal_odds"] for b in receipt["books"]] == [[1.9, 2.1], [1.75, 2.25]]
    assert [b["price_timestamp"] for b in receipt["books"]] == [stamp(-40), stamp(-80)]
    assert away.normalized_probability == pytest.approx((1.9 / 4 + 1.75 / 4) / 2)
    assert away.baseline_timestamp == stamp(-40)
    assert away.price_timestamp == stamp(-80)


def test_draw_and_total_remain_separate_even_with_identical_decimal_prices():
    a = book("A", market("h2h", -60, ("Away", 2), ("Draw", 3.2), ("Home", 2)),
             market("totals", -40, ("Under", 2, 2.5), ("Over", 2, 2.5)))
    b = book("B", prices(-30))
    for item in fixture(a, b).outcomes:
        row = record(item)
        assert item.source_count == 1
        assert not feed.baseline_issues(row, CLOCK)
        assert feed.baseline_issues(dict(row, prediction="Other"), CLOCK)
        assert feed.baseline_issues(dict(row, market_type="spreads"), CLOCK)


def test_changed_total_retires_previous_line_even_when_old_price_is_higher():
    earlier = market("totals", -90, ("Over", 2.3, 7.5), ("Under", 1.65, 7.5))
    later = market("totals", -20, ("Over", 1.9, 8.5), ("Under", 1.9, 8.5))
    for books in permutations([book("A", earlier), book("A", later)]):
        current = fixture(*books)
        assert {item.point for item in current.outcomes} == {8.5}


@pytest.mark.parametrize("replacement", [
    market("h2h", -10), dict(prices(-20), status="suspended"),
    dict(prices(-20), last_update="malformed"), dict(prices(-20), last_update=None),
    prices(1), market("h2h", -10, ("Wrong", 1.4), ("Away", 2.1)),
    market("h2h", -10, ("Home", 1.9), ("Away", 2, 2.5)),
])
def test_invalid_or_withdrawn_new_market_cannot_restore_an_old_offer(replacement):
    for books in permutations([book("A", prices(-50)), book("A", replacement)]):
        assert fixture(*books) is None


def test_stale_book_cannot_rename_or_dilute_a_fresh_observation():
    recent = book("A", prices(-15, 2.2))
    old = dict(book("A", prices(-900, 9.9)), title="Expired")
    for books in permutations([recent, old]):
        current = fixture(*books)
        assert all(item.best_bookmaker == "Book A" for item in current.outcomes)
        assert all(item.source_count == 1 for item in current.outcomes)


def test_component_age_cannot_hide_behind_latest_baseline_time_or_best_price():
    # Best price and newest book are both fresh, yet a third book is stale
    # under the stricter five-minute forward validation policy.
    result = fixture(book("A", prices(-301, 1.8)), book("B", prices(-10, 2.2)), book("C", prices(-5, 1.9)))
    row = record(next(item for item in result.outcomes if item.name == "Home"))
    assert row["baseline_timestamp"] == stamp(-5)
    assert row["price_timestamp"] == stamp(-10)
    assert "stale_baseline_component" in feed.baseline_issues(row, CLOCK)


@pytest.mark.parametrize("change", [
    {"event_id": "different"}, {"sport_key": "other"}, {"event_start_utc": stamp(3700)},
    {"price_timestamp": stamp(-1)}, {"baseline_timestamp": stamp(-1)}, {"baseline_probability": .91},
    {"prediction_timestamp": stamp(-100)}, {"decimal_price": 1.4}, {"bookmaker": "Wrong book"},
    {"line_point": 1.5}, {"baseline_components_json": ""}, {"baseline_components_json": "broken"},
])
def test_replay_must_match_fixture_market_score_and_clocks(change):
    item = fixture(book("A", prices())).outcomes[0]
    assert feed.baseline_issues({**record(item), **change}, CLOCK)


def test_tampered_opposing_side_or_duplicate_book_cannot_support_baseline():
    item = fixture(book("A", prices(-90)), book("B", prices(-10))).outcomes[0]
    row = record(item)
    for mutation in ("duplicate", "bad price", "side", "future", "missing", "unexpected"):
        receipt = json.loads(row["baseline_components_json"])
        book_a = receipt["books"][0]
        if mutation == "duplicate":
            receipt["books"].append(book_a)
        elif mutation == "bad price":
            book_a["decimal_odds"][0] += .5
        elif mutation == "side":
            receipt["selections"][1]["selection"] = "Other"
        elif mutation == "future":
            book_a["price_timestamp"] = stamp(10)
        elif mutation == "missing":
            book_a["decimal_odds"].pop()
        else:
            book_a["extra_field"] = True
        assert feed.baseline_issues(dict(row, baseline_components_json=json.dumps(receipt, sort_keys=True, separators=(",", ":"))), CLOCK)


@pytest.mark.parametrize("invalid", [True, 1, "1_0", "+150", "2,5"])
def test_provider_decimal_price_rejects_ambiguous_or_nondecimal_input(invalid):
    assert fixture(book("A", prices(home_price=invalid))) is None


def test_forward_ledger_stores_all_contributors_and_rechecks_each_time(tmp_path):
    from autonomous_betting_agent import forward_ledger as journal

    path = tmp_path / "private.sqlite"
    rows = []
    for age in (-300, -301):
        result = fixture(book("A", prices(age, 1.8)), book("B", prices(-10, 2.2)))
        row = record(next(o for o in result.outcomes if o.name == "Home"))
        rows.append(dict(row, model_probability=row["baseline_probability"],
                         model_probability_source="market_baseline_only"))
    ranked = [dict(_capture_index=i, model_probability_clean=r["model_probability"]) for i, r in enumerate(rows)]
    first, second = journal.capture_scan(rows, ranked, {0, 1}, route="pro_predictor", path=path, now=CLOCK,
        limits={"model_probability_clean": 0, "model_market_edge": 0, "scanner_strength_score": 0, "agent_score": 0})
    assert not first["quality_issues"]
    assert "stale_baseline_component" in second["quality_issues"]
    restored = journal.history(first["prediction_id"], path=path)["forecast"]
    assert restored["baseline_components_json"] == rows[0]["baseline_components_json"]
    assert not restored["training_allowed"] and not restored["promotion_allowed"]


def test_undated_research_cannot_pass_forward_quality():
    undated = prices()
    del undated["last_update"]
    item = fixture(book("A", undated)).outcomes[0]
    assert item.baseline_timestamp == item.price_timestamp == ""
    assert "missing_or_future_baseline_component" in feed.baseline_issues(record(item), CLOCK)


def test_event_replays_with_reordered_books_or_outcomes_contribute_once(monkeypatch):
    a, b = book("A", prices()), book("B", prices(-90, 2.3))
    changed_order = prices()
    changed_order["outcomes"].reverse()
    monkeypatch.setattr(feed, "fetch_odds", lambda *args, **kwargs: [event(a, b), event(b, book("A", changed_order))])
    result, = feed.scan_market("local", "test_feed", now=CLOCK)
    assert all(o.source_count == 2 for o in result.outcomes)


@pytest.mark.parametrize("change", [
    {"last_update": stamp(-910)}, {"status": "in progress"}, {"suspended": True},
    {"price_timestamp": stamp(1)}, {"price_status": "stale"},
])
def test_unavailable_or_out_of_sync_opposing_side_prevents_normalization(change):
    pair = prices()
    pair["outcomes"][1].update(change)
    assert fixture(book("A", pair)) is None


def test_partial_period_prices_are_excluded_from_full_match_consensus():
    first_half = dict(prices(-10, 5.5), market_period="first_half")
    result = fixture(book("A", prices()), book("B", first_half))
    assert all(o.source_count == 1 for o in result.outcomes)
    assert all(o.best_bookmaker == "Book A" for o in result.outcomes)


def test_title_only_replay_does_not_create_an_extra_provider_vote():
    original = book("A", prices())
    duplicate = dict(original)
    del duplicate["key"]
    for books in permutations([original, duplicate, book("B", prices(-20, 2.2))]):
        current = fixture(*books)
        assert current.bookmaker_count == 2
        assert all(o.source_count == 2 for o in current.outcomes)
        assert all(not feed.baseline_issues(record(o), CLOCK) for o in current.outcomes)


def test_american_format_cannot_be_relabelled_a_decimal_price():
    from autonomous_betting_agent.market_quote import decimal_odds

    assert decimal_odds({"price": "+150"}) is None
    assert decimal_odds({"american_odds": "+150"}) == 2.5
    assert decimal_odds({"price": 2.5, "american_odds": "+150"}) == 2.5
    assert decimal_odds({"price": 2.5, "american_odds": "-150"}) is None
