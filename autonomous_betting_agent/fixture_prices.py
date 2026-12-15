"""Read Football-Data.co.uk's UK-time fixtures and results CSVs, without I/O.

Field definitions: https://www.football-data.co.uk/notes.txt. A file's download
time is not the bookmaker's quote time. Never synthesize a last_update.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

_MAX_BYTES = 2_000_000
_MAX_EVENTS = 2500
_LONDON = ZoneInfo("Europe/London")
_REQUIRED = {"Div", "Date", "Time", "HomeTeam", "AwayTeam"}
_RESULTS = {"FTHG", "FTAG", "FTR", "HG", "AG", "RES", "HTHG", "HTAG", "HTR"}

# Some lower divisions don't have a corresponding provider league. Keep them
# separate rather than attaching them to the country's top flight.
_LEAGUES = {
    "E0": ("epl", "English Premier League"),
    "E1": ("efl_champ", "English Championship"),
    "E2": ("england_league1", "English League One"),
    "E3": ("england_league2", "English League Two"),
    "EC": ("england_national_league", "English National League"),
    "SC0": ("spl", "Scottish Premiership"),
    "SC1": ("scotland_championship", "Scottish Championship"),
    "SC2": ("scotland_league1", "Scottish League One"),
    "SC3": ("scotland_league2", "Scottish League Two"),
    "D1": ("germany_bundesliga", "German Bundesliga"),
    "D2": ("germany_bundesliga2", "German 2. Bundesliga"),
    "I1": ("italy_serie_a", "Italian Serie A"),
    "I2": ("italy_serie_b", "Italian Serie B"),
    "F1": ("france_ligue_one", "French Ligue 1"),
    "F2": ("france_ligue_two", "French Ligue 2"),
    "SP1": ("spain_la_liga", "Spanish La Liga"),
    "SP2": ("spain_segunda_division", "Spanish Segunda División"),
    "N1": ("netherlands_eredivisie", "Dutch Eredivisie"),
    "B1": ("belgium_first_div", "Belgian First Division A"),
    "P1": ("portugal_primeira_liga", "Portuguese Primeira Liga"),
    "T1": ("turkey_super_league", "Turkish Süper Lig"),
    "G1": ("greece_super_league", "Greek Super League"),
}
# Alias groups are complete 1X2 markets, never parts of a composite quote.
_BOOKS = (
    ("bet365", "Bet365", ("B365",)),
    ("betfair", "Betfair", ("BF",)),
    ("betfred", "Betfred", ("BFD",)),
    ("betmgm", "BetMGM", ("BMGM",)),
    ("betvictor", "BetVictor", ("BV", "VC")),
    ("bluesquare", "Blue Square", ("BS",)),
    ("bwin", "Bwin", ("BW",)),
    ("coral", "Coral", ("CL",)),
    ("gamebookers", "Gamebookers", ("GB",)),
    ("interwetten", "Interwetten", ("IW",)),
    ("ladbrokes", "Ladbrokes", ("LB",)),
    ("paddypower", "Paddy Power", ("PP",)),
    ("pinnacle", "Pinnacle", ("P", "PS")),
    ("skybet", "Sky Bet", ("SK",)),
    ("sportingodds", "Sporting Odds", ("SO",)),
    ("sportingbet", "Sportingbet", ("SB",)),
    ("stanjames", "Stan James", ("SJ",)),
    ("stanleybet", "Stanleybet", ("SY",)),
    ("williamhill", "William Hill", ("WH",)),
    ("onexbet", "1xBet", ("1XB",)),
    ("betfair_ex_uk", "Betfair Exchange", ("BFE",)),
)
_TOTALS = {"B365", "P", "GB", "BFE"}
_HANDICAPS = {"B365", "P", "GB", "LB", "BFE"}


def _kickoff(day: str, clock: str) -> datetime:
    if not re.fullmatch(r"[0-9]{1,2}/[0-9]{1,2}/(?:[0-9]{2}|[0-9]{4})", day):
        raise ValueError
    if not re.fullmatch(r"[0-9]{1,2}:[0-9]{2}", clock):
        raise ValueError
    date_format = "%d/%m/%Y" if len(day.split("/")[-1]) == 4 else "%d/%m/%y"
    local = datetime.strptime(f"{day} {clock}", date_format + " %H:%M").replace(tzinfo=_LONDON)
    # UK clock changes can make a local wall time nonexistent or ambiguous.
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError
    return local


def _team(value: str) -> str:
    name = unicodedata.normalize("NFKC", value)
    if (not name.isprintable() or len(name) > 120 or not any(c.isalpha() for c in name)
            or name[0] in "=+-@" or any(c in name for c in "<>|:/")
            or name.casefold() in {"draw", "over", "under", "tbd", "n/a", "none", "null"}):
        raise ValueError
    return " ".join(name.split())


def _prices(row: dict, prefix: str, suffixes: tuple) -> tuple:
    cells = [row.get(prefix + suffix, "") for suffix in suffixes]
    if not all(cells):
        return ()
    if not all(re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,8})?", x) for x in cells):
        raise ValueError
    prices = tuple(float(x) for x in cells)
    # Some archives contain zero sentinels for unavailable prices.
    return prices if min(prices) > 1 else ()


def _handicap(row: dict, prefix: str) -> float | None:
    # Older books recorded a separate home handicap; never borrow a different
    # book's line or the closing AHCh. Reject conflicting home points.
    points = set()
    fields = ("AHh", prefix + "AH") if prefix in {"LB", "GB", "B365"} else ("AHh",)
    for field in fields:
        text = row.get(field, "")
        if text:
            if not re.fullmatch(r"[+-]?[0-9]{1,2}(?:\.[0-9]{1,4})?", text):
                raise ValueError
            points.add(float(text))
    if len(points) != 1:
        return None
    point = points.pop()
    # Quarter handicaps split the stake. ABA's ordinary spread settlement
    # supports wins, losses and pushes only.
    return point if (2 * point).is_integer() else None


def _books(row: dict, home: str, away: str) -> list[dict]:
    books = []
    for key, title, aliases in _BOOKS:
        prefix = aliases[0]
        markets = []
        hda = {_prices(row, code, ("H", "D", "A")) for code in aliases} - {()}
        if len(hda) == 1:
            markets.append({"key": "h2h", "outcomes": [
                {"name": name, "price": price}
                for name, price in zip((home, "Draw", away), hda.pop())
            ]})
        if prefix in _TOTALS and (prices := _prices(row, prefix, (">2.5", "<2.5"))):
            markets.append({"key": "totals", "outcomes": [
                {"name": name, "price": price, "point": 2.5}
                for name, price in zip(("Over", "Under"), prices)
            ]})
        if prefix in _HANDICAPS and (prices := _prices(row, prefix, ("AHH", "AHA"))):
            point = _handicap(row, prefix)
            if point is not None:
                markets.append({"key": "spreads", "outcomes": [
                    {"name": home, "price": prices[0], "point": point},
                    {"name": away, "price": prices[1], "point": -point},
                ]})
        if markets:
            books.append({"key": key, "title": title, "markets": markets})
    return books


def _parse(data: bytes) -> list[dict]:
    if not isinstance(data, bytes) or not 0 < len(data) <= _MAX_BYTES or b"\x00" in data:
        raise ValueError
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    fields = [cell.strip() for cell in next(reader, [])]
    if (not _REQUIRED.issubset(fields) or len(fields) > 256
            or len(set(f.casefold() for f in fields)) != len(fields)
            or any(not f or len(f) > 64 or not f.isprintable() for f in fields)):
        raise ValueError
    result_fields = [f for f in fields if f.upper() in _RESULTS]
    seen = set()
    events = []
    for cells in reader:
        if not cells:
            continue
        if len(events) >= _MAX_EVENTS or len(cells) != len(fields):
            raise ValueError
        row = {k: v.strip() for k, v in zip(fields, cells)}
        division = row["Div"]
        key, title = _LEAGUES[division]
        local = _kickoff(row["Date"], row["Time"])
        kickoff = local.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        home, away = _team(row["HomeTeam"]), _team(row["AwayTeam"])
        teams = tuple(sorted((home.casefold(), away.casefold())))
        identity = (division, local.date(), teams)
        if teams[0] == teams[1] or identity in seen:
            raise ValueError
        seen.add(identity)
        canonical = "|".join((division, kickoff, home.casefold(), away.casefold()))
        events.append({
            "id": "fd_" + hashlib.sha256(canonical.encode()).hexdigest(),
            "sport_key": "soccer_" + key, "sport_title": title, "commence_time": kickoff,
            "home_team": home, "away_team": away,
            "completed": any(row[k] for k in result_fields),
            "bookmakers": _books(row, home, away),
        })
    if not events:
        raise ValueError
    return events


def football_data_events(data: bytes) -> list[dict]:
    """Parse at most 2 MB / 2,500 timed matches. Reject malformed input atomically."""
    try:
        return _parse(data)
    except (ValueError, KeyError, OverflowError, csv.Error):
        # Do not expose raw CSV contents through exception details.
        pass
    raise ValueError("invalid_football_data")
