"""Project a validated ABA Odds snapshot into the public v4 event structure.

This module performs no data acquisition. Freshness and market eligibility are
evaluated by compare_odds when the snapshot is read.
"""
from __future__ import annotations

from calendar import timegm
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from .market_quote import utc_time


def _date(stamp: datetime, fmt: str) -> str | int:
    if fmt == "unix":
        return timegm(stamp.utctimetuple())
    return stamp.isoformat().replace("+00:00", "Z")


def _american(price: float) -> int:
    """Display American odds as whole numbers, rounding ties away from zero."""
    profit = Decimal(str(price)) - 1
    odds = 100 * profit if profit >= 1 else -100 / profit
    return int(odds.to_integral_value(rounding=ROUND_HALF_UP))


def _books(lines: list[dict], markets: tuple[str, ...], bookmakers: tuple[str, ...],
           odds_format: str, date_format: str) -> list[dict]:
    # compare_odds splits a book's simultaneous observations by line. Group
    # them back together without combining markets with different clocks.
    by_book = {}
    for line in sorted(lines, key=lambda m: (m["key"], m["line"])):
        kind = line["key"]
        if kind not in markets:
            continue
        for book in line["books"]:
            key = book["key"]
            if bookmakers and key not in bookmakers:
                continue
            stamp = utc_time(book["observed_at"])
            title, snapshots = by_book.setdefault(key, (book["title"], {}))
            sides = snapshots.setdefault((kind, stamp), [])
            # The normalized outcomes hold the signed point for each side,
            # including the inverse away handicap. Their best prices and
            # best-book timestamps must never replace this book's own data.
            for side, price in zip(line["outcomes"], book["prices"], strict=True):
                quote = {"name": side["name"], "price": _american(price) if odds_format == "american" else price}
                if side["point"] is not None:
                    quote["point"] = side["point"]
                sides.append(quote)

    result = []
    for key, (title, snapshots) in sorted(by_book.items()):
        entry = {"key": key, "title": title, "markets": []}
        for (kind, stamp), sides in snapshots.items():
            market = {"key": kind, "outcomes": sides}
            if stamp is not None:
                market["last_update"] = _date(stamp, date_format)
            entry["markets"].append(market)
        # Some clients fall back to a book clock for an undated market.
        # Only supply that fallback when it is true for every market.
        stamps = {stamp for _, stamp in snapshots}
        if len(stamps) == 1 and None not in stamps:
            entry["last_update"] = _date(stamps.pop(), date_format)
        result.append(entry)
    return result


def project_events(
    report: dict,
    sport_key: str,
    *,
    markets: tuple[str, ...] = ("h2h",),
    bookmakers: tuple[str, ...] = (),
    event_ids: tuple[str, ...] = (),
    commence_from: datetime | None = None,
    commence_to: datetime | None = None,
    odds_format: str = "decimal",
    date_format: str = "iso",
    events_only: bool = False,
) -> list[dict]:
    """Filter a compare_odds report by exact keys and an inclusive time range.

    The events listing omits odds and ignores price filters. For the odds
    listing, 'upcoming' returns the first eight qualifying events across sports.
    """
    if odds_format not in ("decimal", "american") or date_format not in ("iso", "unix"):
        raise ValueError("unsupported_format")
    for bound in (commence_from, commence_to):
        if bound is not None and (not isinstance(bound, datetime) or bound.utcoffset() is None):
            raise ValueError("timezone_required")
    if commence_from and commence_to and commence_from > commence_to:
        raise ValueError("invalid_time_range")

    upcoming = sport_key == "upcoming" and not events_only
    candidates = []
    for event in report["events"]:
        if not upcoming and event["sport_key"] != sport_key:
            continue
        if event_ids and event["id"] not in event_ids:
            continue
        if event.get("completed") or any(m["timing"] == "historical" for m in event["markets"]):
            continue
        start = utc_time(event["commence_time"])
        if start is None or (commence_from and start < commence_from) or (commence_to and start > commence_to):
            continue
        candidates.append((start, event))

    result = []
    for start, event in sorted(candidates, key=lambda pair: (pair[0], pair[1]["id"])):
        item = {key: event[key] for key in ("id", "sport_key", "sport_title", "home_team", "away_team")}
        item.update(commence_time=_date(start, date_format), source="aba_odds_v1",
                    research_only=True, actionable=False)
        if not events_only:
            books = _books(event["markets"], markets, bookmakers, odds_format, date_format)
            if not books:
                continue
            item["bookmakers"] = books
        result.append(item)
        if upcoming and len(result) == 8:
            break
    return result
