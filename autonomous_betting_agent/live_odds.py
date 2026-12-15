from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Dict, Iterator, List, Mapping, Optional

import requests

from .learning import ProbabilityCalibrator
from .odds_api import is_research_projection
from .market_quote import MAX_AGE, PRICE_TIMES, TRUE, decimal_odds, number, utc_time

API_HOST = "https://api.the-odds-api.com"
PLACEHOLDER_KEY_PARTS = ("your_", "placeholder", "example", "test_key", "demo_key", "real_odds_api_key", "api_key_here")


@dataclass(frozen=True)
class SportInfo:
    key: str
    group: str
    title: str
    description: str
    active: bool
    has_outrights: bool


@dataclass(frozen=True)
class OutcomePrice:
    name: str
    average_price: float
    raw_probability: float
    normalized_probability: float
    source_count: int
    best_price: Optional[float] = None
    worst_price: Optional[float] = None
    price_range: Optional[float] = None
    best_bookmaker: Optional[str] = None
    market: str = "h2h"
    point: Optional[float] = None
    market_overround: Optional[float] = None
    price_timestamp: str = ""
    baseline_timestamp: str = ""
    shadow_probability: Optional[float] = None
    baseline_components_json: str = ""


@dataclass(frozen=True)
class MarketLine:
    market: str
    name: str
    point: Optional[float]
    average_price: float
    source_count: int
    best_price: Optional[float] = None
    worst_price: Optional[float] = None
    price_range: Optional[float] = None
    best_bookmaker: Optional[str] = None


@dataclass(frozen=True)
class LiveEventSummary:
    event_id: str
    sport_key: str
    sport_title: str
    commence_time: str
    home_team: str
    away_team: str
    favorite: str
    favorite_probability: float
    outcomes: List[OutcomePrice]
    bookmaker_count: int
    cycle_notes: List[str]
    market_overround: float = 0.0
    spreads: List[MarketLine] = None
    totals: List[MarketLine] = None


MARKET_LABELS = {
    "spreads": "Point spread",
    "totals": "Game total",
}

THREE_API_EXCLUDED_SPORT_TOKENS = (" tennis ", " atp ", " wta ")


def _sport_text(*values: Any) -> str:
    parts: list[str] = []
    for item in values:
        parts.extend(str(item or "").lower().replace("-", " ").replace("_", " ").split())
    return " " + " ".join(parts) + " "


def is_three_api_supported_sport(sport_key: Any, sport_title: Any = "", group: Any = "", description: Any = "") -> bool:
    """Return False for sports that should not be included in a three-API Pro Predictor scan."""
    text = _sport_text(sport_key, sport_title, group, description)
    return not any(token in text for token in THREE_API_EXCLUDED_SPORT_TOKENS)


def looks_like_placeholder_key(value: Any) -> bool:
    key = str(value or "").strip().lower()
    if not key:
        return True
    if len(key) < 16:
        return True
    return any(part in key for part in PLACEHOLDER_KEY_PARTS)


def validate_api_key(api_key: str) -> str:
    key = str(api_key or "").strip()
    if looks_like_placeholder_key(key):
        raise RuntimeError("Invalid or placeholder Odds API key. Replace it with a real key in Streamlit secrets or the page input before scanning live odds.")
    return key


def get_api_key(explicit_key: Optional[str] = None) -> str:
    key = explicit_key or os.getenv("THE_ODDS_API_KEY") or os.getenv("ODDS_API_KEY") or ""
    return validate_api_key(key)


def _get_json(path: str, params: Dict[str, Any]) -> Any:
    params = dict(params)
    params["apiKey"] = validate_api_key(str(params.get("apiKey", "")))
    try:
        response = requests.get(f"{API_HOST}{path}", params=params, timeout=20)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        # The original exception includes a URL with the API key. Never chain it
        # into an error shown by Streamlit or recorded in a public diagnosis.
        status = getattr(exc.response, "status_code", None)
        if status == 401:
            raise RuntimeError("Odds API rejected the key with 401 Unauthorized.") from None
        if status == 429:
            raise RuntimeError("Odds API quota/rate limit reached. Wait for quota reset or reduce scan size.") from None
        raise RuntimeError("Odds API request failed. Check the provider and retry.") from None
    if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
        raise RuntimeError("Unexpected Odds API response format.")
    return payload


def list_sports(api_key: str, include_all: bool = False) -> List[SportInfo]:
    payload = _get_json("/v4/sports/", {"apiKey": api_key, "all": str(include_all).lower()})
    sports: List[SportInfo] = []
    for item in payload:
        sport = SportInfo(
            key=str(item.get("key", "")),
            group=str(item.get("group", "")),
            title=str(item.get("title", "")),
            description=str(item.get("description", "")),
            active=bool(item.get("active", False)),
            has_outrights=bool(item.get("has_outrights", False)),
        )
        if is_three_api_supported_sport(sport.key, sport.title, sport.group, sport.description):
            sports.append(sport)
    return sports


def fetch_odds(
    api_key: str,
    sport_key: str,
    regions: str = "us,eu,uk",
    markets: str = "h2h,spreads,totals",
    odds_format: str = "decimal",
) -> List[Dict[str, Any]]:
    if not is_three_api_supported_sport(sport_key):
        return []
    params = {
        "apiKey": api_key,
        "regions": regions,
        "markets": markets,
        "oddsFormat": odds_format,
        "dateFormat": "iso",
    }
    return list(_get_json(f"/v4/sports/{sport_key}/odds/", params))


def outcome_overround(event: LiveEventSummary, outcome: OutcomePrice) -> float | None:
    """Older summaries only measured the moneyline margin at the event level."""
    margin = getattr(outcome, "market_overround", None)
    if margin is None and getattr(outcome, "market", "h2h") == "h2h":
        return getattr(event, "market_overround", None)
    return margin


def _name(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _items(value: Any) -> list | tuple:
    return value if isinstance(value, (list, tuple)) else ()


def _book_lines(market: dict, sides: tuple[str, ...],
                stamp: datetime | None) -> dict[float | None, tuple[float, ...] | None]:
    """Pair sides inside one market snapshot. A spread is keyed by the home handicap."""
    kind = _name(market["key"])
    names = {side.casefold(): i for i, side in enumerate(sides)}
    lines: dict[float | None, dict[int, float | None]] = {}
    for quote in _items(market.get("outcomes")):
        if not isinstance(quote, dict) or quote.get("description") or _unavailable(quote):
            return {}
        # Provider markets are atomic observations. A different timestamp on
        # one side cannot be represented as the same normalized book.
        if any(k in quote and (stamp is None or utc_time(quote[k]) != stamp)
               for k in ("last_update", *PRICE_TIMES)):
            return {}
        side = names.get(_name(quote.get("name")).casefold())
        if side is None:
            return {}
        point = None
        if kind == "h2h":
            if quote.get("point") is not None:
                return {}
        else:
            point = number(quote.get("point"))
            if point is None or (kind == "totals" and point < 0):
                continue
            if kind == "spreads" and side == 1:
                point = -point
            if point == 0:
                point = 0.0  # Canonicalize negative zero for display and grouping.
        prices = lines.setdefault(point, {})
        price = decimal_odds(quote) if "price" in quote else None
        if price is None or price <= 1 or (side in prices and prices[side] != price):
            prices[side] = None
        else:
            prices[side] = price

    result = {}
    for point, prices in lines.items():
        size = 3 if 2 in prices else 2
        # A missing or conflicting quote cannot be repaired from a different snapshot.
        result[point] = tuple(prices[i] for i in range(size)) if all(prices.get(i) for i in range(size)) else None
    return result


def _display_line_name(line: MarketLine) -> str:
    label = MARKET_LABELS.get(line.market, line.market)
    if line.point is None:
        return f"{label}: {line.name}"
    if line.market == "spreads":
        point = f"{line.point:+}".removesuffix(".0")
    else:
        point = str(line.point).removesuffix(".0")
    return f"{label}: {line.name} {point}"


def _contract_sides(home: str, away: str) -> dict[str, tuple[str, ...]]:
    return {"h2h": (home, away, "Draw"), "spreads": (home, away), "totals": ("Over", "Under")}


@dataclass(frozen=True)
class _Snapshot:
    title: str
    observed: datetime | None
    lines: dict[float | None, tuple[float, ...] | None]


def _unavailable(record: dict) -> bool:
    if any(record.get(k) is not None and str(record[k]).strip() for k in ("period", "market_period")):
        return True
    return any(_name(record.get(k)).casefold().replace("-", "_").replace(" ", "_") in {
        "suspended", "closed", "unavailable", "blocked", "cancelled", "canceled",
        "postponed", "final", "in_progress", "in_play", "live", "settled", "stale", "expired",
    } for k in ("status", "event_status", "market_status", "price_status")) or any(
        str(record.get(k)).strip().casefold() in TRUE for k in ("suspended", "closed", "is_live", "in_play", "stale"))


def _current_market(snapshots: list[_Snapshot], now: datetime | None) -> _Snapshot | None:
    """Resolve a book's full market update *before* indexing individual lines.

    A withdrawal or a move from 7.5 to 8.5 retires the former offer. Combining
    separate observations of opposite sides would manufacture a price pair.
    """
    times = {snapshot.observed for snapshot in snapshots}
    if None in times:
        if len(times) > 1:
            return None
        latest = None
    else:
        latest = max(times)
        if now is not None and not timedelta(0) <= now - latest < MAX_AGE:
            return None
    current = [snapshot for snapshot in snapshots if snapshot.observed == latest]
    first = current[0]
    return first if all(s == first for s in current[1:]) else None


def _market_snapshots(event: dict, sides: dict, now: datetime | None):
    snapshots = defaultdict(list)
    aliases = defaultdict(set)
    books = [b for b in _items(event.get("bookmakers")) if isinstance(b, dict)]
    for book in books:
        title, key = _name(book.get("title")), _name(book.get("key"))
        if title and key:
            aliases[title.casefold()].add(key.casefold())
    for book in books:
        title = _name(book.get("title")) or _name(book.get("key"))
        if not title:
            continue
        key = _name(book.get("key")).casefold()
        if not key:
            # A repeated title-only receipt cannot create a second vote for
            # the same keyed book. Never guess between several provider IDs.
            candidates = aliases[title.casefold()]
            if len(candidates) > 1:
                continue
            key = next(iter(candidates), title.casefold())
        for market in _items(book.get("markets")):
            if not isinstance(market, dict):
                continue
            kind = _name(market.get("key"))
            if kind not in sides:
                continue
            stamp = utc_time(market.get("last_update", book.get("last_update")))
            # Explicit invalid timestamps have no safe ordering. Totally
            # undated legacy snapshots are retained for research only.
            missing = "last_update" not in market and "last_update" not in book
            usable = (stamp or missing) and not (_unavailable(book) or _unavailable(market))
            lines = _book_lines(market, sides[kind], stamp) if usable else {}
            snapshots[key, kind].append(_Snapshot(title, stamp, lines))
    grouped = defaultdict(dict)
    for (key, kind), versions in snapshots.items():
        snapshot = _current_market(versions, now)
        if snapshot:
            for point, prices in snapshot.lines.items():
                if prices:
                    grouped[kind, point][key] = (snapshot, prices)
    for (kind, point), books in grouped.items():
        if now is not None and any(s.observed for s, _ in books.values()):
            books = {k: (s, p) for k, (s, p) in books.items() if s.observed}
        # Do not pool three-way prices with two-way prices.
        size = max(len(prices) for _, prices in books.values())
        selected = {k: (s, p) for k, (s, p) in sorted(books.items()) if len(p) == size}
        yield kind, point, sides[kind][:size], selected


def _line_point(kind: str, point: float | None, side: int) -> float | None:
    return -point if kind == "spreads" and side == 1 and point else point


def _receipt(event: Mapping[str, Any], kind: str, point: float | None, sides: tuple[str, ...],
             quotes: dict, titles: dict, timestamps: dict) -> str:
    """Store exact paired prices, sharing contract metadata across all contributors."""
    return json.dumps({
        "event_id": _name(event.get("id")), "sport_key": _name(event.get("sport_key")),
        "event_start_utc": _name(event.get("commence_time")),
        "home_team": _name(event.get("home_team")), "away_team": _name(event.get("away_team")),
        "market": kind,
        "selections": [{"selection": side, "line": _line_point(kind, point, i)}
                       for i, side in enumerate(sides)],
        "books": [
            {"book_key": key, "sportsbook": titles[key],
             "price_timestamp": timestamps[key].isoformat() if timestamps[key] else "",
             "decimal_odds": quotes[key]}
            for key in sorted(quotes)
        ],
    }, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _consensus(event: Mapping[str, Any], kind: str, point: float | None, sides: tuple[str, ...],
               quotes: dict[str, tuple[float, ...]], titles: dict[str, str],
               timestamps: dict[str, datetime | None]) -> Iterator[tuple[MarketLine, OutcomePrice]]:
    """Remove each book's own margin before averaging, with one vote per book."""
    implied = {key: tuple(1 / price for price in prices) for key, prices in quotes.items()}
    totals = {key: math.fsum(probs) for key, probs in implied.items()}
    margin = mean(total - 1 for total in totals.values())
    baseline_time = max(timestamps.values()).isoformat() if all(timestamps.values()) else ""
    receipt = _receipt(event, kind, point, sides, quotes, titles, timestamps)
    for i, side in enumerate(sides):
        prices = {key: quote[i] for key, quote in quotes.items()}
        best = max(prices, key=prices.get)
        worst = min(prices.values())
        signed_point = _line_point(kind, point, i)
        line = MarketLine(
            market=kind, name=side, point=signed_point, average_price=mean(prices.values()),
            source_count=len(quotes), best_price=prices[best], worst_price=worst,
            price_range=prices[best] - worst, best_bookmaker=titles[best],
        )
        yield line, OutcomePrice(
            name=side if kind == "h2h" else _display_line_name(line),
            average_price=line.average_price,
            raw_probability=mean(probs[i] for probs in implied.values()),
            normalized_probability=mean(probs[i] / totals[key] for key, probs in implied.items()),
            source_count=line.source_count, best_price=line.best_price, worst_price=line.worst_price,
            price_range=line.price_range, best_bookmaker=line.best_bookmaker,
            market=kind, point=signed_point, market_overround=margin,
            price_timestamp=timestamps[best].isoformat() if timestamps[best] else "",
            baseline_timestamp=baseline_time, baseline_components_json=receipt,
        )


def baseline_issues(row: Mapping[str, Any], clock: datetime) -> list[str]:
    """Replay a scanner receipt for the private forward journal.

    This checks arithmetic and chronology only. A matching, locally supplied
    snapshot is not independent provider authentication.
    """
    raw = row.get("baseline_components_json")
    if not isinstance(raw, str) or not raw:
        return ["missing_baseline_components"]
    try:
        return _replay_baseline(row, clock, json.loads(raw))
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, RecursionError):
        return ["invalid_baseline_components"]


def _replay_baseline(row: Mapping[str, Any], clock: datetime, receipt: dict) -> list[str]:
    predicted = utc_time(row.get("prediction_timestamp"))
    start = utc_time(row.get("event_start_utc"))
    if not predicted or not start or not predicted <= clock < start:
        return ["invalid_baseline_clock"]
    kind, point = row["market_type"], row["line_point"]
    sides = _contract_sides(_name(row["home_team"]), _name(row["away_team"]))[kind]
    if kind == "h2h":
        if point is not None:
            return ["invalid_baseline_line"]
        if len(receipt["selections"]) == 2:
            sides = sides[:2]
    else:
        point = number(receipt["selections"][0]["line"])
        if point is None or (kind == "totals" and point < 0) or number(row["line_point"]) is None:
            return ["invalid_baseline_line"]
    quotes, titles, timestamps = {}, {}, {}
    for book in receipt["books"]:
        key, title = _name(book["book_key"]).casefold(), _name(book["sportsbook"])
        if not key or not title or key in quotes:
            return ["invalid_baseline_book"]
        stamp = utc_time(book["price_timestamp"])
        if not stamp or stamp > predicted:
            return ["missing_or_future_baseline_component"]
        if clock - stamp > timedelta(minutes=5):
            return ["stale_baseline_component"]
        prices = tuple(number(p) for p in book["decimal_odds"])
        if len(prices) != len(sides) or any(p is None or p <= 1 for p in prices):
            return ["invalid_baseline_prices"]
        quotes[key], titles[key], timestamps[key] = prices, title, stamp
    if not quotes:
        return ["missing_baseline_components"]
    event = {"id": row["event_id"], "sport_key": row["sport_key"], "commence_time": row["event_start_utc"],
             "home_team": row["home_team"], "away_team": row["away_team"]}
    for _, item in _consensus(event, kind, point, sides, quotes, titles, timestamps):
        # Scanner receipts are canonical, including paired sides, signed lines,
        # book identities and timestamps. Extra fields or duplicate keys fail.
        if item.baseline_components_json != row["baseline_components_json"]:
            return ["baseline_contract_mismatch"]
        if item.name == row["prediction"] and item.point == row["line_point"]:
            if (item.normalized_probability != row["baseline_probability"]
                    or item.baseline_timestamp != row["baseline_timestamp"]):
                return ["baseline_probability_or_time_mismatch"]
            if (item.best_price != row["decimal_price"] or item.best_bookmaker != row["bookmaker"]
                    or item.price_timestamp != row["price_timestamp"]):
                return ["baseline_best_offer_mismatch"]
            return []
    return ["baseline_selection_mismatch"]


def summarize_event(event: Dict[str, Any], *, now: datetime | None = None) -> Optional[LiveEventSummary]:
    """Parse recorded snapshots. Live scans supply a clock for pre-event filtering."""
    if not isinstance(event, dict) or is_research_projection(event):
        return None
    if not is_three_api_supported_sport(event.get("sport_key", ""), event.get("sport_title", "")):
        return None
    if _unavailable(event):
        return None
    if now is not None:
        start = utc_time(event.get("commence_time"))
        if not start or start <= now or not _name(event.get("id")) or event.get("completed"):
            return None
    home, away = _name(event.get("home_team")), _name(event.get("away_team"))
    if not home or not away or home.casefold() == away.casefold():
        return None
    sides = _contract_sides(home, away)
    h2h: list[OutcomePrice] = []
    lines: list[tuple[MarketLine, OutcomePrice]] = []
    sources: set[str] = set()
    for kind, point, participants, books in _market_snapshots(event, sides, now):
        quotes = {key: prices for key, (_, prices) in books.items()}
        times = {key: s.observed for key, (s, _) in books.items()}
        titles = {key: s.title for key, (s, _) in books.items()}
        sources.update(quotes)
        for line, outcome in _consensus(event, kind, point, participants, quotes, titles, times):
            if kind == "h2h":
                h2h.append(outcome)
            else:
                lines.append((line, outcome))
    if not sources:
        return None

    h2h.sort(key=lambda item: item.normalized_probability, reverse=True)
    lines.sort(key=lambda pair: (pair[0].market, pair[0].name, pair[0].point))
    outcomes = h2h + [outcome for _, outcome in lines]
    favorite = h2h[0] if h2h else max(outcomes, key=lambda item: item.normalized_probability)
    cycle_notes = [
        "Only complete quotes for the same participants and line contribute to each comparison.",
        "Each bookmaker contributes once per line. Probabilities are normalized within each book before averaging.",
    ]
    return LiveEventSummary(
        event_id=str(event.get("id", "")),
        sport_key=str(event.get("sport_key", "")),
        sport_title=str(event.get("sport_title", event.get("sport_key", ""))),
        commence_time=str(event.get("commence_time", "")),
        home_team=home, away_team=away,
        favorite=favorite.name, favorite_probability=favorite.normalized_probability,
        outcomes=outcomes, bookmaker_count=len(sources), cycle_notes=cycle_notes,
        market_overround=favorite.market_overround,
        spreads=[line for line, _ in lines if line.market == "spreads"],
        totals=[line for line, _ in lines if line.market == "totals"],
    )


def _load_calibrator(path: str | Path | None) -> ProbabilityCalibrator | None:
    if path is None:
        return None
    try:
        candidate = Path(path)
        if not candidate.exists():
            return None
        return ProbabilityCalibrator.load(candidate)
    except (OSError, ValueError, json.JSONDecodeError, TypeError):
        return None


def _apply_calibration(summary: LiveEventSummary, calibrator: ProbabilityCalibrator) -> LiveEventSummary:
    h2h = [outcome for outcome in summary.outcomes if getattr(outcome, "market", "h2h") == "h2h"]
    if not h2h:
        return summary
    adjusted = [calibrator.apply(outcome.normalized_probability) for outcome in h2h]
    total = sum(adjusted)
    if not total > 0 or not all(0 <= value <= 1 for value in adjusted):
        return summary
    # Historical learned_state is not a release authorization and can never
    # change the observed de-vigged baseline, ranking, or displayed favorite.
    shadow = iter(value / total for value in adjusted)
    return replace(summary, outcomes=[
        replace(outcome, shadow_probability=next(shadow)) if outcome.market == "h2h" else outcome
        for outcome in summary.outcomes
    ], cycle_notes=[*summary.cycle_notes, "Shadow calibration only. Original market probabilities retained."])


def scan_market(
    api_key: str,
    sport_key: str,
    regions: str = "us,eu,uk",
    max_events: int = 25,
    markets: str = "h2h,spreads,totals",
    learned_state_path: str | Path | None = None,
    *, now: datetime | None = None,
) -> List[LiveEventSummary]:
    if not is_three_api_supported_sport(sport_key):
        return []
    events = fetch_odds(api_key, sport_key=sport_key, regions=regions, markets=markets)
    calibrator = _load_calibrator(learned_state_path)
    summaries: List[LiveEventSummary] = []
    as_of = now or datetime.now(timezone.utc)
    fixtures = defaultdict(list)
    for event in events:
        if not isinstance(event, dict) or event.get("sport_key") != sport_key:
            continue
        key = _name(event.get("id")).casefold()
        # Conflicting versions of a fixture must not count as independent
        # observations, nor can their books be safely spliced together.
        fixtures[key].append(event)
    for versions in fixtures.values():
        if len(summaries) >= max_events:
            break
        first = versions[0]
        summary = summarize_event(first, now=as_of)
        if summary is None:
            continue
        # Compare the canonical receipts so that wire ordering alone does not
        # invalidate an otherwise exact replay of the same event.
        if any(other != first and summarize_event(other, now=as_of) != summary for other in versions[1:]):
            continue
        if calibrator is not None and calibrator.events_trained > 0:
            summary = _apply_calibration(summary, calibrator)
        summaries.append(summary)
    return summaries
