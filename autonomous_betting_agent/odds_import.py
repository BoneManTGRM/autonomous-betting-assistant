"""Strict offline inputs for the ABA comparison API. No keys, URLs or network calls."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
import json
import math
import re
import unicodedata

CSV_HEADER = ("event_id,sport_key,sport_title,commence_time,home_team,away_team,"
              "bookmaker,market,selection,point,decimal_odds,last_update\n")
_MAX_BYTES, _MAX_EVENTS, _MAX_QUOTES = 2_000_000, 2_500, 30_000
_EVENT = {"id", "sport_key", "sport_title", "commence_time", "home_team", "away_team"}
_MARKETS = {"h2h", "spreads", "totals"}
_STATUS = {"status", "event_status", "market_status", "price_status"}
_OFF = {"suspended", "closed", "stale", "completed", "is_live", "in_play", "withdrawn", "disabled"}
_ON = {"active", "available", "enabled"}
_TRADABLE = {"active", "available", "open", "upcoming", "scheduled", "pre_match", "pregame", "pre_game"}
_CLOCK = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
                    r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-5][0-9])")


def _decode(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= _MAX_BYTES:
        raise ValueError
    return data.decode("utf-8-sig")


def _text(raw):
    if not isinstance(raw, str) or len(raw) > 200 or not raw.isprintable():
        raise ValueError
    value = " ".join(unicodedata.normalize("NFKC", raw).split())
    if (not value or len(value) > 200 or value[0] in "=+-@"
            or value.casefold() in {"none", "nan", "null", "unknown", "n/a"}
            or any(c in value for c in ("<", ">", "://", "@", "="))):
        raise ValueError
    return value


def _time(raw):
    if not isinstance(raw, str) or not _CLOCK.fullmatch(raw) or raw.endswith("-00:00"):
        raise ValueError
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc).isoformat()


def _number(value, *, price):
    # Decode numeric tokens via Decimal so the conversion to float cannot
    # turn different lines into an apparent pair or round a price upward.
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError
    parsed = float(value)
    if not math.isfinite(parsed) or Decimal(str(parsed)) != value:
        raise ValueError
    # Positive whole American prices can arrive as e.g. 150 without '+'.
    if price and (parsed <= 1 or (parsed >= 100 and parsed.is_integer())):
        raise ValueError
    return parsed


def _restricted(item, allowed):
    # Never ignore unsupported expiry, period, identity, odds or status aliases.
    # v4 links and source IDs are optional ancillary metadata, never exported.
    if not isinstance(item, dict) or item.keys() - allowed - _STATUS - _ON - _OFF - {"link", "sid"}:
        raise ValueError
    if any(type(item[k]) is not bool for k in (_OFF | _ON) & item.keys()):
        raise ValueError
    if (any(item[k] for k in _OFF & item.keys()) or any(not item[k] for k in _ON & item.keys())
            or any(not isinstance(item[k], str) or item[k].strip().casefold() not in _TRADABLE
                   for k in _STATUS & item.keys())):
        return {"status": "suspended"}
    return {}


def _identity(row):
    event = {k: _text(row[k]) for k in sorted(_EVENT - {"commence_time"})}
    event["commence_time"] = _time(row["commence_time"])
    if len({event["home_team"].casefold(), event["away_team"].casefold(), "draw"}) != 3:
        raise ValueError
    return event


def _register(index, event):
    key = event["id"].casefold()
    if key not in index:
        if len(index) >= _MAX_EVENTS:
            raise ValueError
        index[key] = dict(event, bookmakers=[])
    elif any(index[key].get(k) != event.get(k) for k in _EVENT | {"status"}):
        raise ValueError
    return index[key]["bookmakers"]


def _book_label(value):
    label = _text(value)
    words = re.sub(r"[\W_]+", " ", label.casefold()).strip()
    if (not words or {"consensus", "average", "avg"}.intersection(words.split())
            or words in {"best", "best price", "best odds", "market", "aggregate", "composite", "max"}):
        raise ValueError
    return label


def _kind(raw):
    if not isinstance(raw, str) or raw not in _MARKETS:
        raise ValueError
    return raw


def _quote(quote, kind):
    outcome = {"name": _text(quote["name"]), "price": _number(quote["price"], price=True)}
    if kind == "h2h":
        if quote.get("point") is not None:
            raise ValueError
    else:
        point = _number(quote["point"], price=False)
        if kind == "totals" and point <= 0:
            raise ValueError
        outcome["point"] = point
    return outcome


def _snapshot(market, book):
    output = _restricted(market, {"key", "last_update", "outcomes"})
    kind = output["key"] = _kind(market["key"])
    if "last_update" in market:
        output["last_update"] = _time(market["last_update"])
    stamp = output.get("last_update", book.get("last_update"))
    quotes = market.get("outcomes", [])
    if not isinstance(quotes, list) or (not quotes and not (output.get("status") or book.get("status"))):
        raise ValueError
    output["outcomes"] = []
    for q in quotes:
        blocked = _restricted(q, {"name", "price", "point", "last_update", "bet_limit"})
        if "last_update" in q and _time(q["last_update"]) != stamp:
            raise ValueError
        if blocked:
            # Withdraw the entire observation, not just the suspended side.
            output.update(blocked)
        elif not output.get("status") and not book.get("status"):
            output["outcomes"].append(_quote(q, kind))
    if output.get("status") or book.get("status"):
        output["outcomes"] = []
    return output


def _unique(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError
    return result


def _invalid(_):
    raise ValueError


def read_odds_json(data: bytes) -> list[dict]:
    """Import an array of v4 events. Preserve book updates, including withdrawals."""
    try:
        rows = json.loads(_decode(data), object_pairs_hook=_unique, parse_constant=_invalid,
                          parse_float=Decimal, parse_int=Decimal)
        if not isinstance(rows, list) or not 0 < len(rows) <= _MAX_EVENTS:
            raise ValueError
        events = {}
        count = 0
        for row in rows:
            status = _restricted(row, _EVENT | {"bookmakers"})
            books = _register(events, {**_identity(row), **status})
            if not isinstance(row["bookmakers"], list):
                raise ValueError
            for source in row["bookmakers"]:
                book = _restricted(source, {"key", "title", "last_update", "markets"})
                book.update(key=_book_label(source["key"]), title=_book_label(source["title"]))
                if "last_update" in source:
                    book["last_update"] = _time(source["last_update"])
                # A missing book market has no identity to which we could
                # safely attach a withdrawal of a prior price.
                if not isinstance(source["markets"], list) or not source["markets"]:
                    raise ValueError
                book["markets"] = []
                for market in source["markets"]:
                    book["markets"].append(_snapshot(market, book))
                    count += max(1, len(market.get("outcomes", [])))
                    if count > _MAX_QUOTES:
                        raise ValueError
                books.append(book)
        return list(events.values())
    except (InvalidOperation, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        raise ValueError("invalid_odds_json") from None


def _decimal(text, *, price=False):
    pattern = r"[0-9]+(?:\.[0-9]+)?" if price else r"[+-]?[0-9]+(?:\.[0-9]+)?"
    if len(text) > 50 or not re.fullmatch(pattern, text):
        raise ValueError
    return Decimal(text)


def read_quotes_csv(data: bytes) -> list[dict]:
    """Group sides by event, book, market and exact observation instant only."""
    try:
        reader = csv.DictReader(StringIO(_decode(data), newline=""), strict=True)
        required = set(CSV_HEADER.strip().split(","))
        hdr = reader.fieldnames or []
        if len(set(hdr)) != len(hdr) or set(hdr) not in (required, required | {"status"}):
            raise ValueError
        events, snapshots = {}, {}
        for i, row in enumerate(reader):
            if i >= _MAX_QUOTES or None in row or None in row.values():
                raise ValueError
            books = _register(events, _identity({**row, "id": row["event_id"]}))
            title = _book_label(row["bookmaker"])
            kind = _kind(row["market"])
            stamp = _time(row["last_update"]) if row["last_update"] else None
            status = row.get("status") or "open"
            if status not in {"open", "suspended", "closed"}:
                raise ValueError
            key = (_text(row["event_id"]), title, kind, stamp)
            if key not in snapshots:
                market = {"key": kind, "outcomes": []}
                if stamp:
                    market["last_update"] = stamp
                books.append({"key": title, "title": title, "markets": [market]})
                snapshots[key] = market
            market = snapshots[key]
            if status != "open":
                market.update(status="suspended", outcomes=[])
            elif not market.get("status"):
                side = {"name": row["selection"], "price": _decimal(row["decimal_odds"], price=True)}
                if row["point"]:
                    side["point"] = _decimal(row["point"])
                market["outcomes"].append(_quote(side, kind))
        if not events:
            raise ValueError
        return list(events.values())
    except (InvalidOperation, ValueError, KeyError, TypeError, csv.Error, OverflowError):
        raise ValueError("invalid_quotes_csv") from None
