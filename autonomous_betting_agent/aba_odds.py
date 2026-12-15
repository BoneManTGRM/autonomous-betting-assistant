"""ABA Odds v1. Compare authorized snapshots, without a provider account or network.

The Streamlit desk and the optional private HTTP adapter call the same function.
A reported price is not an attestation, an independent forecast or a trade.
"""
from __future__ import annotations

import csv
import io
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone

from .fixture_prices import football_data_events
from .live_odds import (_Snapshot, _book_lines, _consensus, _contract_sides,
                        _current_market, _unavailable)
from .market_quote import MAX_AGE, utc_time
from .odds_import import read_odds_json, read_quotes_csv
from .security import escape_csv_formula_value

READERS = {"quotes_csv": read_quotes_csv, "odds_json": read_odds_json, "football_data": football_data_events}
MARKETS = {"h2h": "moneyline", "spreads": "spread", "totals": "total"}


def _book_id(value):
    return re.sub(r"[\W_]+", "", value.casefold())


def _quotes(event, now, excluded):
    """Resolve the latest atomic update before choosing a line or best price."""
    sides = _contract_sides(event["home_team"], event["away_team"])
    versions, aliases = defaultdict(list), defaultdict(set)
    for book in event["bookmakers"]:
        key, title = _book_id(book["key"]), _book_id(book["title"])
        # Exchange offers require stake/commission treatment that this fixed
        # odds comparison does not model. Never present those as a better book.
        if any("exchange" in name or name.startswith(("betfairex", "matchbook", "smarkets"))
               for name in (key, title)):
            excluded["unsupported"] += len(book["markets"])
            continue
        aliases[title].add(key)
        for market in book["markets"]:
            kind = market["key"]
            observed = utc_time(market.get("last_update", book.get("last_update")))
            blocked = _unavailable(market) or _unavailable(book)
            lines = {} if blocked else _book_lines(market, sides[kind], observed)
            versions[key, kind].append(_Snapshot(book["title"], observed, lines))

    grouped = defaultdict(dict)
    for (key, kind), history in sorted(versions.items()):
        if any(len(aliases[_book_id(s.title)]) > 1 for s in history):
            excluded["conflict"] += 1
            continue
        current = _current_market(history, now)
        if current is None:
            dates = {s.observed for s in history}
            if None in dates:
                reason = "conflict"
            elif max(dates) > now:
                reason = "future_time"
            elif now - max(dates) >= MAX_AGE:
                reason = "expired"
            else:
                reason = "conflict"
            excluded[reason] += 1
            continue
        if replaced := sum(s.observed != current.observed for s in history):
            excluded["superseded"] += replaced
        if not current.lines:
            excluded["unavailable"] += 1
        for point, prices in current.lines.items():
            if not prices:
                excluded["incomplete"] += 1
            elif point is not None and not (point * 2).is_integer():
                excluded["unsupported"] += 1
            else:
                grouped[kind, point][key] = (current, prices)

    for (kind, point), books in sorted(grouped.items()):
        size = max(len(prices) for _, prices in books.values())
        if kind == "h2h" and event["sport_key"].casefold().startswith("soccer"):
            size = 3
        same = {k: v for k, v in books.items() if len(v[1]) == size}
        if len(same) < len(books):
            excluded["incomplete"] += len(books) - len(same)
        if not same:
            continue
        dated = {k: v for k, v in same.items() if v[0].observed}
        if dated and len(dated) != len(same):
            excluded["undated_ignored"] += len(same) - len(dated)
        yield kind, point, sides[kind][:size], dated or same


def _market(event, start, kind, point, sides, selected):
    prices = {k: p for k, (_, p) in selected.items()}
    titles = {k: s.title for k, (s, _) in selected.items()}
    times = {k: s.observed for k, (s, _) in selected.items()}
    books = []
    for k, stamp in times.items():
        expiry = None if not stamp else stamp + min(MAX_AGE, start - stamp)
        books.append({
            "key": k, "title": titles[k], "prices": list(prices[k]),
            "overround": math.fsum(1 / p for p in prices[k]) - 1,
            "observed_at": stamp.isoformat() if stamp else None,
            "expires_at": expiry.isoformat() if expiry else None,
        })
    by_name = {b["title"]: b for b in books}
    outcomes = []
    for line, price in _consensus(event, kind, point, sides, prices, titles, times):
        best = by_name[line.best_bookmaker]
        outcomes.append({
            "name": line.name, "point": line.point,
            "best_price": line.best_price, "best_book": best["title"],
            "observed_at": best["observed_at"], "expires_at": best["expires_at"],
            "implied_probability": 1 / line.best_price,
            "market_probability": price.normalized_probability,
            "fair_market_odds": 1 / price.normalized_probability,
        })
    return {
        "key": kind, "line": point, "book_count": len(books), "books": books, "outcomes": outcomes,
        "timing": "historical" if event.get("completed") else "recent" if any(times.values()) else "undated",
        "expires_at": min((b["expires_at"] for b in books if b["expires_at"]), default=None),
        "conditional_on_no_push": point is not None and point.is_integer(),
    }


def compare_odds(data: bytes, format: str, *, now: datetime | None = None) -> dict:
    """Compare one snapshot at a time. Do not combine separate HTTP requests."""
    if not isinstance(format, str) or format not in READERS:
        raise ValueError("unsupported_format")
    if now is None:
        now = datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("timezone_required")
    now = now.astimezone(timezone.utc)
    excluded = Counter()
    events = []
    identities = set()
    for event in READERS[format](data):
        start = utc_time(event["commence_time"])
        # A second provider ID for one fixture is ambiguous. Do not duplicate
        # the event or merge odds when the home and away assignments may differ.
        identity = (event["sport_key"].casefold(), start, frozenset(
            event[k].casefold() for k in ("home_team", "away_team")))
        if identity in identities:
            raise ValueError("duplicate_event")
        identities.add(identity)
        if not start or _unavailable(event) or (event.get("completed") and start > now):
            excluded["unavailable"] += 1
            continue
        if start <= now and not event.get("completed"):
            excluded["started"] += 1
            continue
        markets = [_market(event, start, *args) for args in _quotes(event, now, excluded)]
        if markets:
            metadata = {k: event[k] for k in ("id", "sport_key", "sport_title", "home_team", "away_team", "commence_time")}
            events.append(dict(metadata, markets=markets))
        else:
            excluded["no_market"] += 1
    return {
        "schema": "aba-odds-v1", "source": format, "as_of_utc": now.isoformat(),
        "research_only": True, "actionable": False,
        "events": sorted(events, key=lambda e: (utc_time(e["commence_time"]), e["id"])),
        "exclusions": dict(sorted(excluded.items())),
    }


def export_csv(report: dict) -> bytes:
    """One research row per best available side. Never manufacture a model score."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow((
        "event_id", "event", "home_team", "away_team", "sport", "league", "event_start_utc",
        "market_type", "selection", "line", "sportsbook", "decimal_odds", "odds_source",
        "price_timestamp", "expires_at_utc", "market_probability", "book_count", "timing",
        "source_mode", "provider_verified", "sports_analysis_supported", "watch_only",
        "conditional_on_no_push", "as_of_utc", "market_expires_at_utc",
    ))
    for event in report["events"]:
        home, away = event["home_team"], event["away_team"]
        for market in event["markets"]:
            for outcome in market["outcomes"]:
                row = (
                    event["id"], f"{away} @ {home}", home, away, event["sport_key"], event["sport_title"],
                    event["commence_time"], MARKETS[market["key"]], outcome["name"], outcome["point"],
                    outcome["best_book"], outcome["best_price"], "aba_odds_v1_" + report["source"],
                    outcome["observed_at"], outcome["expires_at"], outcome["market_probability"],
                    market["book_count"], market["timing"], "research", False, False, True,
                    market["conditional_on_no_push"], report["as_of_utc"], market["expires_at"],
                )
                writer.writerow(escape_csv_formula_value(x) if isinstance(x, str) else x for x in row)
    return stream.getvalue().encode("utf-8")
