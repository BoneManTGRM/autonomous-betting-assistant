"""Synthetic input-contract fixtures. No provider calls or real keys."""
import csv
from io import StringIO
import json

import pytest

from autonomous_betting_agent.odds_import import CSV_HEADER, read_odds_json, read_quotes_csv
from autonomous_betting_agent.live_odds import summarize_event
from autonomous_betting_agent.market_quote import utc_time


STAMP = "2027-02-01T20:00:00Z"
LATER = "2027-02-01T20:05:00Z"
START = "2027-02-01T22:00:00Z"


def event():
    return dict(id="event-1", sport_key="basketball_nba", sport_title="Basketball",
                commence_time=START, home_team="North", away_team="South",
                bookmakers=[dict(key="book", title="Book", last_update=STAMP, markets=[
                    dict(key="h2h", outcomes=[dict(name="North", price=1.91), dict(name="South", price=2)])])])


def read(*rows):
    return read_odds_json(json.dumps(rows).encode())


def quote(**changes):
    return dict(event_id="event-1", sport_key="basketball_nba", sport_title="Basketball",
                commence_time=START, home_team="North", away_team="South", bookmaker="Book",
                market="h2h", selection="North", point="", decimal_odds="1.91", last_update=STAMP) | changes


def table(*rows, extra=False):
    out = StringIO()
    writer = csv.DictWriter(out, fieldnames=CSV_HEADER.strip().split(",") + (["status"] if extra else []))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def test_decimal_json_handoff_is_projection_only_and_never_creates_a_time():
    e = event()
    book = e["bookmakers"][0]
    market = book["markets"][0]
    book["link"] = "https://example.invalid/?key=private"
    market["sid"] = "private"
    market["outcomes"][0]["bet_limit"] = 300
    imported, = read(e)
    assert "private" not in json.dumps(imported)
    assert imported["bookmakers"][0]["last_update"] == utc_time(STAMP).isoformat()
    assert "last_update" not in imported["bookmakers"][0]["markets"][0]
    a, b = summarize_event(imported, now=utc_time(LATER)).outcomes
    assert a.best_price == 1.91 and b.best_price == 2
    assert a.price_timestamp == utc_time(STAMP).isoformat()
    del book["last_update"]
    assert "last_update" not in str(read(e))
    market["last_update"] = LATER
    assert read(e)[0]["bookmakers"][0]["markets"][0]["last_update"] == utc_time(LATER).isoformat()


def test_derivative_markets_preserve_opposite_handicaps_and_distinct_lines():
    data = table(quote(market="spreads", point="-2.5"), quote(market="spreads", selection="South", point="+2.5"),
                 *(quote(market="totals", point=p, selection=s) for p in ("200.5", "201") for s in ("Over", "Under")))
    e, = read_quotes_csv(data)
    result = summarize_event(e, now=utc_time(LATER))
    assert [(p.name, p.point) for p in result.spreads] == [("North", -2.5), ("South", 2.5)]
    assert {p.point for p in result.totals} == {200.5, 201}


def test_csv_has_bom_support_utc_equivalence_no_fabricated_time_or_added_votes():
    rows = [quote(home_team=" Ｎorth  "), quote(selection="South", last_update="2027-02-01T14:00-06:00")]
    e, = read_quotes_csv(table(*rows))
    assert len(e["bookmakers"]) == 1 and e["home_team"] == "North"
    market, = e["bookmakers"][0]["markets"]
    assert len(market["outcomes"]) == 2 and market["last_update"] == utc_time(STAMP).isoformat()
    missing, = read_quotes_csv(table(*(r | {"last_update": ""} for r in rows)))
    assert "last_update" not in json.dumps(missing)
    assert read_quotes_csv(table(quote(home_team="A, B")))[0]["home_team"] == "A, B"


@pytest.mark.parametrize("source", ["json", "csv"])
def test_withdrawal_and_newer_incomplete_snapshot_cannot_revive_an_old_quote(source):
    rows = [quote(), quote(selection="South")]
    for remove in (True, False):
        if source == "json":
            second = event()
            market = second["bookmakers"][0]["markets"][0]
            market["last_update"] = LATER
            if remove:
                market.update(status="closed", outcomes=[])
            else:
                market["outcomes"].pop()
            result = read(event(), second)
        else:
            latest = quote(last_update=LATER)
            if remove:
                latest.update(status="suspended", selection="", decimal_odds="")
            result = read_quotes_csv(table(*rows, latest, extra=True))
        assert len(result) == 1 and len(result[0]["bookmakers"]) == 2
        assert summarize_event(result[0], now=utc_time(LATER)) is None


@pytest.mark.parametrize("level, change", [
    ("e", {"status": "in_play"}), ("e", {"completed": True}), ("b", {"active": False}),
    ("b", {"closed": True}), ("m", {"market_status": "withdrawn"}), ("m", {"enabled": False}),
    ("q", {"price_status": "suspended"}), ("q", {"status": "unknown"}), ("m", {"stale": True}),
])
def test_suspensions_preserved_on_each_level(level, change):
    e = event()
    b = e["bookmakers"][0]
    m = b["markets"][0]
    {"e": e, "b": b, "m": m, "q": m["outcomes"][0]}[level].update(change)
    assert summarize_event(read(e)[0], now=utc_time(LATER)) is None


@pytest.mark.parametrize("raw", [b'[]', b'{}', b'null', b'[{"bad":1,"bad":2}]', b'\xff', b'[' * 5000,
                                 b"[NaN]", b"[Infinity]", b" " * 2_000_001])
def test_reject_bad_json(raw):
    with pytest.raises(ValueError, match="^invalid_odds_json$"):
        read_odds_json(raw)


@pytest.mark.parametrize("bad", ["1.93", True, None, -110, "+150", 110, 150.0, 1, 0, float("nan"), float("inf")])
def test_json_decimal_only(bad):
    e = event()
    e["bookmakers"][0]["markets"][0]["outcomes"][0]["price"] = bad
    with pytest.raises(ValueError, match="^invalid_odds_json$"):
        read(e)


@pytest.mark.parametrize("changes", [
    {"expires_at_utc": STAMP}, {"event_start_utc": START}, {"home_team": "Ｕnknown"}, {"home_team": "south"},
    {"away_team": "Draw"}, {"sport_key": "\u202e"}, {"commence_time": "2027-02-01T22:00"},
    {"commence_time": "2027-02-01T22:00:00-00:00"}, {"completed": "true"}, {"bookmakers": {}},
])
def test_reject_bad_json_identity_and_unsupported_fields(changes):
    with pytest.raises(ValueError, match="^invalid_odds_json$"):
        read(event() | changes)


@pytest.mark.parametrize("changes", [
    {"expires": STAMP}, {"price_timestamp": STAMP}, {"period": "1Q"}, {"key": "alternate_totals"},
    {"outcomes": {}}, {"last_update": None}, {"last_update": ""}, {"last_update": "2027-02-01T12:34:00+05:60"},
])
def test_reject_unsupported_market_fields_and_bad_dates(changes):
    e = event()
    e["bookmakers"][0]["markets"][0].update(changes)
    with pytest.raises(ValueError, match="^invalid_odds_json$"):
        read(e)


def test_reject_duplicate_price_aliases_conflicting_dates_and_events():
    e = event()
    for extra in ({"decimal_odds": 2.5}, {"american_odds": 150}, {"last_update": LATER}):
        row = event()
        row["bookmakers"][0]["markets"][0]["outcomes"][0].update(extra)
        with pytest.raises(ValueError, match="^invalid_odds_json$"):
            read(row)
    with pytest.raises(ValueError, match="^invalid_odds_json$"):
        read(e, e | {"home_team":"Other"})
    for raw in ('"price": 1, "price": 1.91', '"price": 1.910000000000000000001'):
        with pytest.raises(ValueError, match="^invalid_odds_json$"):
            read_odds_json(json.dumps([e]).replace('"price": 1.91', raw).encode())


@pytest.mark.parametrize("changes", [
    {"decimal_odds": s} for s in ("+150","-150","1,4","0","100","150.0","1e2","nan","1_0","2.00000000000000000001")
] + [
    {"bookmaker": "market_average"}, {"home_team": "=1+1"}, {"away_team":" －1"}, {"sport_title":"\nNBA"},
    {"last_update":"2027-02-01T00:00"}, {"last_update":"not a date"}, {"selection":"=formula"},
    {"point":"+2"}, {"market":"totals", "point":"-1"}, {"market":"spreads"}, {"market":"props"},
])
def test_invalid_csv_input(changes):
    with pytest.raises(ValueError, match="^invalid_quotes_csv$"):
        read_quotes_csv(table(quote(**changes)))


def test_bad_csv_structure_and_conflict():
    valid = table(quote())
    for raw in (b'', b'\xff', CSV_HEADER.encode(), valid.replace(b'away_team', b'home_team'),
                valid.replace(b'event_id',b'apiKey'), valid[:-2]+b',extra\n', valid+b'"unclosed\n',
                table(quote(),quote(commence_time=LATER)), table(quote(status="bogus"), extra=True)):
        with pytest.raises(ValueError, match="^invalid_quotes_csv$"):
            read_quotes_csv(raw)


def test_count_limits_bound_both_formats(monkeypatch):
    from autonomous_betting_agent import odds_import as parser

    row = quote()
    monkeypatch.setattr(parser, "_MAX_QUOTES", 1)
    with pytest.raises(ValueError, match="invalid_quotes_csv"):
        read_quotes_csv(table(row, row))
    with pytest.raises(ValueError, match="invalid_odds_json"):
        read(event())
    monkeypatch.setattr(parser, "_MAX_QUOTES", 4)
    monkeypatch.setattr(parser, "_MAX_EVENTS", 1)
    with pytest.raises(ValueError, match="invalid_quotes_csv"):
        read_quotes_csv(table(row, row | {"event_id": "event2"}))
    with pytest.raises(ValueError, match="invalid_odds_json"):
        read(event(),event() | {"id":"event2"})


def test_explicitly_timed_suspended_side_cannot_admit_the_other_outcomes():
    e = event()
    market = e["bookmakers"][0]["markets"][0]
    market["outcomes"].append(dict(name="Draw", status="suspended", last_update=STAMP))
    imported, = read(e)
    rendered, = imported["bookmakers"][0]["markets"]
    assert rendered["outcomes"] == [] and rendered["status"] == "suspended"
