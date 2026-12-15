"""Offline Football-Data.co.uk public schema checks and malformed-input cases."""
import csv
import io
import json

import pytest

from autonomous_betting_agent.fixture_prices import football_data_events


def sample(**changes):
    values = dict(Div="E0", Date="15/12/2026", Time="19:45", HomeTeam="Home", AwayTeam="Away")
    values.update(changes)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(values)
    writer.writerow(values.values())
    return buf.getvalue().encode()


def event(**changes):
    return football_data_events(sample(**changes))[0]


def book(game, key="bet365"):
    entry, = [b for b in game["bookmakers"] if b["key"] == key]
    return {m["key"]: m["outcomes"] for m in entry["markets"]}


def test_fixtures_csv_three_complete_markets_with_no_quote_time():
    # Selected fields from the 15 December 2026 fixtures.csv snapshot.
    game, = football_data_events(
        b"\xef\xbb\xbfDiv,Date,Time,HomeTeam,AwayTeam,B365H,B365D,B365A,B365>2.5,B365<2.5,AHh,B365AHH,B365AHA\r\n"
        b"E1,15/12/2026,19:45,Barnsley,Milton Keynes Dons,3.2,4.1,1.95,1.48,2.6,0.5,1.85,2\r\n"
    )
    assert game["sport_key"] == "soccer_efl_champ"
    assert game["commence_time"] == "2026-12-15T19:45:00Z"
    assert game["completed"] is False
    assert "last_update" not in json.dumps(game)
    assert book(game) == {
        "h2h": [{"name": "Barnsley", "price": 3.2}, {"name": "Draw", "price": 4.1},
                {"name": "Milton Keynes Dons", "price": 1.95}],
        "totals": [{"name": "Over", "price": 1.48, "point": 2.5},
                   {"name": "Under", "price": 2.6, "point": 2.5}],
        "spreads": [{"name": "Barnsley", "price": 1.85, "point": 0.5},
                    {"name": "Milton Keynes Dons", "price": 2.0, "point": -0.5}],
    }


def test_historical_summer_time_results_masked_and_preclose_only():
    # Selected fields from mmz4281/2122/I1.csv. FT, closing and split handicaps stay out.
    game, = football_data_events(
        b"Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,B365H,B365D,B365A,PSH,PSD,PSA,"
        b"P>2.5,P<2.5,AHh,B365AHH,B365AHA,PAHH,PAHA,B365CH,B365CD,B365CA\n"
        b"I1,21/08/2021,17:30,Inter,Genoa,4,0,H,1.33,5.25,9,1.36,5.37,9.65,"
        b"1.67,2.33,-1.25,1.75,2.05,1.81,2.11,1.28,5.75,11\n"
    )
    assert game["completed"] is True and game["commence_time"] == "2021-08-21T16:30:00Z"
    assert set(book(game)) == {"h2h"}
    assert [v["price"] for v in book(game)["h2h"]] == [1.33, 5.25, 9]
    assert [v["price"] for v in book(game, "pinnacle")["totals"]] == [1.67, 2.33]
    assert "spreads" not in book(game, "pinnacle")
    assert not {"FTHG", "FTAG", "FTR", "scores"}.intersection(game)


def test_exchange_and_sportsbook_have_separate_prices():
    game = event(BFH=2, BFD=3, BFA=4, BFDH=5, BFDD=6, BFDA=7,
                 BFEH=1.26, BFED=7.8, BFEA=12, BFEAHH=1.96, BFEAHA=1.98, AHh=-2,
                 **{"BFE>2.5": 1.27, "BFE<2.5": 4.5})
    assert book(game, "betfair")["h2h"][1]["price"] == 3
    assert book(game, "betfred")["h2h"][1]["price"] == 6
    exchange = book(game, "betfair_ex_uk")
    assert exchange["spreads"][1]["point"] == 2
    assert exchange["totals"][0]["price"] == 1.27
    assert exchange["h2h"][2]["price"] == 12


@pytest.mark.parametrize("field", ["FTHG", "FTAG", "FTR", "HG", "AG", "Res", "HTHG", "HTAG", "HTR"])
def test_even_partial_result_marked_completed_without_leaking_data(field):
    assert event(**{field: "0"})["completed"] is True
    assert event(**{field: ""})["completed"] is False
    assert event(**{field: "sensitive"}) == event(FTR="H")


def test_identity_stable_under_prices_status_and_normalization():
    game = event(HomeTeam="Deportivo  Ávila", AwayTeam="B", Date="15/12/26")
    other = event(HomeTeam="deportivo ávila", AwayTeam="B", FTR="D", B365H=3, B365D=4, B365A=2)
    assert other["id"] == game["id"]
    assert other["id"] != event(HomeTeam="Deportivo Ávila", AwayTeam="B", Div="E1")["id"]
    assert event(HomeTeam='City, FC')["home_team"] == 'City, FC'


@pytest.mark.parametrize("fields", [
    {"AvgH": 1.6, "AvgD": 4, "AvgA": 5, "MaxH": 2, "MaxD": 5, "MaxA": 6},
    {"B365CH": 2, "B365CD": 3, "B365CA": 4, "B365C>2.5": 1.9, "B365C<2.5": 1.9},
    {"B365H": 2, "B365D": 4, "B365CA": 3, "B365>2.5": 1.9, "Max<2.5": 2},
    {"B365H": 2, "B365D": 0, "B365A": 3, "P>2.5": 0, "P<2.5": 0},
    {"PSH": 2, "PD": 3, "PA": 4},
    {"BVH": 2, "BVD": 3, "BVA": 4, "VCH": 5, "VCD": 3, "VCA": 4},
    {"AHCh": 1, "B365AHH": 1.8, "B365AHA": 2},
    {"B365AH": 0, "AHh": 1, "B365AHH": 1.8, "B365AHA": 2},
    {"AHh": -0.75, "B365AHH": 1.8, "B365AHA": 2},
    {"AHh": 1.5, "B365CAHH": 1.8, "B365CAHA": 2},
])
def test_no_fabricated_or_mixed_prices(fields):
    assert event(**fields)["bookmakers"] == []


def test_book_specific_handicap_and_unicode_home_name():
    game = event(HomeTeam="Köln", LBAH="+1", LBAHH=1.87, LBAHA=1.95, B365AHH=1.7, B365AHA=2)
    assert len(game["bookmakers"]) == 1
    assert book(game, "ladbrokes")["spreads"][0] == {"name": "Köln", "point": 1, "price": 1.87}


@pytest.mark.parametrize("payload", [
    None, "raw", b"", b"\xff", b"\x00", b"x" * 2_000_001, b"Div,Date,Time,HomeTeam,AwayTeam\n",
    b"Div,Date,HomeTeam,AwayTeam\nE0,15/12/2026,Home,Away",
    sample().replace(b"AwayTeam", b"HomeTeam"), sample() + b"extra,column\n",
    sample() + b'"private text', sample() + b"E0,15/12/2026,19:45,away,HOME\n",
    sample(Date="31/02/2026"), sample(Div="XX"), sample(Time=""),
    sample(Date="29/03/2026", Time="01:30"), sample(Date="25/10/2026", Time="01:30"),
    sample(HomeTeam=""), sample(AwayTeam=" home "), sample(HomeTeam="Draw"),
    sample(HomeTeam="=private"), sample(HomeTeam="<script>"), sample(HomeTeam="abc\nxyz"),
    sample(B365H="NaN", B365D=3, B365A=4),
    sample(B365H="infinity", B365D=3, B365A=4),
])
def test_malformed_rejected_atomically_without_exception_payload(payload):
    with pytest.raises(ValueError, match="^invalid_football_data$") as exc:
        football_data_events(payload)
    assert exc.value.__context__ is None


def test_match_limit_is_inclusive():
    header = b"Div,Date,Time,HomeTeam,AwayTeam\n"
    rows = b"".join(f"E0,15/12/26,19:45,A{i},B{i}\n".encode() for i in range(2500))
    assert len(football_data_events(header + rows)) == 2500
    with pytest.raises(ValueError, match="^invalid_football_data$"):
        football_data_events(header + rows + b"E0,15/12/26,19:45,C,D")
