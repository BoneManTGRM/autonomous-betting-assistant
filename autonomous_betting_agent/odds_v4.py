"""Selected v4 read operations over private ABA snapshots.

Public field reference https://the-odds-api.com/liveapi/guides/v4/
There is no upstream request, subscription emulation or external credential.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from urllib.parse import parse_qsl, unquote

from .odds_import import _time
from .odds_projection import project_events


class UnknownRoute(Exception):
    """No matching local resource."""


@dataclass(frozen=True)
class Query:
    resource: str
    sport: str = ""
    captured_by: datetime | None = None
    event_id: str | None = None
    event_ids: tuple[str, ...] = ()
    markets: tuple[str, ...] = ("h2h",)
    bookmakers: tuple[str, ...] = ()
    odds_format: str = "decimal"
    date_format: str = "iso"
    start: datetime | None = None
    end: datetime | None = None


_RESOURCE = re.compile(
    r"/v4/(?P<history>historical/)?sports/(?P<sport>[^/]+)/"
    r"(?P<resource>odds|events|events/(?P<event>[^/]+)/odds)/?"
)


def _field(value):
    if not value or value != value.strip() or not value.isprintable() or len(value) > 200:
        raise ValueError
    return value


def _list(value):
    parts = tuple(_field(piece) for piece in value.split(","))
    if len(set(parts)) != len(parts) or len(parts) > 100:
        raise ValueError
    return parts


def _instant(text):
    # Same offset and precision rules as an imported observation.
    return datetime.fromisoformat(_time(text))


def parse_query(path: str, query: str) -> Query:
    if re.search(r"%(?![a-fA-F0-9]{2})", path + query):
        raise ValueError
    pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=9, errors="strict")
    args = dict(pairs)
    if len(args) != len(pairs) or not all(args.values()):
        raise ValueError
    if path in ("/v4/sports", "/v4/sports/"):
        if args:
            raise ValueError
        return Query("sports")
    match = _RESOURCE.fullmatch(path)
    if not match:
        raise UnknownRoute
    sport = _field(unquote(match["sport"], errors="strict"))
    single = match["event"] is not None
    resource = "event_odds" if single else match["resource"]
    event_id = _field(unquote(match["event"], errors="strict")) if single else None
    at = None
    if match["history"]:
        at = _instant(args.pop("date", ""))
        if at > datetime.now(timezone.utc):
            raise ValueError
    if sport == "upcoming" and (resource != "odds" or at is not None):
        raise ValueError
    event_ids = _list(args.pop("eventIds")) if not single and "eventIds" in args else ()
    start = end = None
    if not single and sport != "upcoming":
        start = _instant(args.pop("commenceTimeFrom")) if "commenceTimeFrom" in args else None
        end = _instant(args.pop("commenceTimeTo")) if "commenceTimeTo" in args else None
        if start and end and start > end:
            raise ValueError
    date_format = args.pop("dateFormat", "iso")
    odds_format, markets, books = "decimal", ("h2h",), ()
    if resource != "events":
        odds_format = args.pop("oddsFormat", "decimal")
        markets = _list(args.pop("markets", "h2h"))
        if set(markets) - {"h2h", "spreads", "totals"}:
            raise ValueError
        if "bookmakers" in args:
            books = _list(args.pop("bookmakers"))
    # No regional availability or unsupported extras can be inferred from a file.
    if args or date_format not in {"iso", "unix"} or odds_format not in {"american", "decimal"}:
        raise ValueError
    return Query(resource, sport, captured_by=at, event_id=event_id, event_ids=event_ids,
                 markets=markets, bookmakers=books, odds_format=odds_format, date_format=date_format,
                 start=start, end=end)


def render_query(request: Query, report: dict, archive: dict | None = None):
    if request.resource == "sports":
        # The local catalog establishes only presence and title, not global status.
        sports = {(e["sport_key"], e["sport_title"]) for e in report["events"]
                  if any(m["timing"] != "historical" for m in e["markets"])}
        return [{"key": k, "title": title} for k, title in sorted(sports)]

    data = project_events(
        report, request.sport, markets=request.markets, bookmakers=request.bookmakers,
        event_ids=(request.event_id,) if request.event_id else request.event_ids,
        commence_from=request.start, commence_to=request.end,
        odds_format=request.odds_format, date_format=request.date_format,
        events_only=request.resource == "events",
    )
    if request.event_id:
        if not data:
            raise UnknownRoute
        data = data[0]
    if archive is None:
        return data

    def clock(value):
        if value and request.date_format == "unix":
            # Keep fractional seconds so distinct local captures are navigable.
            return _instant(value).timestamp()
        return value

    return {
        "timestamp": clock(archive["timestamp"]),
        "previous_timestamp": clock(archive["previous_timestamp"]),
        "next_timestamp": clock(archive["next_timestamp"]),
        "research_only": True, "actionable": False, "source": "aba_odds_v1",
        "data": data,
    }
