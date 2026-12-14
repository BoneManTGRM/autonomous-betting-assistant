from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Dict, Iterator, List, Optional

import requests

from .learning import ProbabilityCalibrator
from .market_quote import MAX_AGE, utc_time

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


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _name(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _items(value: Any) -> list | tuple:
    return value if isinstance(value, (list, tuple)) else ()


def _book_lines(market: dict, sides: tuple[str, ...]) -> dict[float | None, tuple[float, ...] | None]:
    """Pair sides inside one market snapshot. A spread is keyed by the home handicap."""
    kind = _name(market["key"])
    names = {side.casefold(): i for i, side in enumerate(sides)}
    lines: dict[float | None, dict[int, float | None]] = {}
    for quote in _items(market.get("outcomes")):
        if not isinstance(quote, dict) or quote.get("description"):
            return {}
        side = names.get(_name(quote.get("name")).casefold())
        if side is None:
            return {}
        point = None
        if kind == "h2h":
            if quote.get("point") is not None:
                return {}
        else:
            point = _number(quote.get("point"))
            if point is None or (kind == "totals" and point < 0):
                continue
            if kind == "spreads" and side == 1:
                point = -point
            if point == 0:
                point = 0.0  # Canonicalize negative zero for display and grouping.
        prices = lines.setdefault(point, {})
        price = _number(quote.get("price"))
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


def _consensus(kind: str, point: float | None, sides: tuple[str, ...],
               quotes: dict[str, tuple[float, ...]], titles: dict[str, str],
               timestamps: dict[str, datetime | None]) -> Iterator[tuple[MarketLine, OutcomePrice]]:
    """Remove each book's own margin before averaging, with one vote per book."""
    implied = {key: tuple(1 / price for price in prices) for key, prices in quotes.items()}
    totals = {key: math.fsum(probs) for key, probs in implied.items()}
    margin = mean(total - 1 for total in totals.values())
    baseline_time = max(timestamps.values()).isoformat() if all(timestamps.values()) else ""
    for i, side in enumerate(sides):
        prices = {key: quote[i] for key, quote in quotes.items()}
        best = max(prices, key=prices.get)
        worst = min(prices.values())
        signed_point = -point if kind == "spreads" and i == 1 and point else point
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
            baseline_timestamp=baseline_time,
        )


def summarize_event(event: Dict[str, Any], *, now: datetime | None = None) -> Optional[LiveEventSummary]:
    """Parse recorded snapshots. Live scans supply a clock for pre-event filtering."""
    if not isinstance(event, dict):
        return None
    if not is_three_api_supported_sport(event.get("sport_key", ""), event.get("sport_title", "")):
        return None
    if now is not None:
        start = utc_time(event.get("commence_time"))
        if not start or start <= now or not _name(event.get("id")) or event.get("completed"):
            return None
    home, away = _name(event.get("home_team")), _name(event.get("away_team"))
    if not home or not away or home.casefold() == away.casefold():
        return None
    sides = {"h2h": (home, away, "Draw"), "spreads": (home, away), "totals": ("Over", "Under")}
    titles: dict[str, str] = {}
    grouped: dict[tuple[str, float | None], dict[str, tuple[float, ...] | None]] = {}
    observed: dict[tuple[str, float | None], dict[str, datetime | None]] = {}
    for book in _items(event.get("bookmakers")):
        if not isinstance(book, dict):
            continue
        title = _name(book.get("title")) or _name(book.get("key"))
        key = (_name(book.get("key")) or title).casefold()
        if not key:
            continue
        titles[key] = title
        for market in _items(book.get("markets")):
            if not isinstance(market, dict):
                continue
            kind = _name(market.get("key"))
            if kind not in sides:
                continue
            timestamp = market.get("last_update", book.get("last_update"))
            stamp = utc_time(timestamp)
            # A present but invalid time is never a usable observation. Missing
            # timestamps are supported only for undated research snapshots.
            if now is not None and (timestamp is not None and not stamp
                                    or stamp and not timedelta(0) <= now - stamp < MAX_AGE):
                continue
            for point, prices in _book_lines(market, sides[kind]).items():
                by_book = grouped.setdefault((kind, point), {})
                times = observed.setdefault((kind, point), {})
                if key in times and stamp != times[key] and stamp and times[key]:
                    if stamp > times[key]:
                        times[key], by_book[key] = stamp, prices
                    continue
                times[key] = stamp if key not in times or times[key] else None
                # Conflicting snapshots have no reliable ordering. Discard both.
                if key in by_book and by_book[key] != prices:
                    by_book[key] = None
                else:
                    by_book[key] = prices

    h2h: list[OutcomePrice] = []
    lines: list[tuple[MarketLine, OutcomePrice]] = []
    sources: set[str] = set()
    for (kind, point), by_book in grouped.items():
        times = observed[kind, point]
        if now is not None and any(times.values()):
            by_book = {k: prices for k, prices in by_book.items() if times[k]}
        # Where a complete draw market exists, two-way quotes are not comparable.
        size = max((len(prices) for prices in by_book.values() if prices), default=0)
        quotes = {key: prices for key, prices in sorted(by_book.items()) if prices and len(prices) == size}
        if not quotes:
            continue
        sources.update(quotes)
        for line, outcome in _consensus(kind, point, sides[kind][:size], quotes, titles, {key: times[key] for key in quotes}):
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
    fixtures: dict[str, dict | None] = {}
    for event in events:
        if not isinstance(event, dict) or event.get("sport_key") != sport_key:
            continue
        key = _name(event.get("id")).casefold()
        # Conflicting versions of a fixture must not count as independent
        # observations, nor can their books be safely spliced together.
        fixtures[key] = event if key not in fixtures or fixtures[key] == event else None
    for event in fixtures.values():
        if len(summaries) >= max_events:
            break
        if event is None:
            continue
        summary = summarize_event(event, now=as_of)
        if summary is not None:
            if calibrator is not None and calibrator.events_trained > 0:
                summary = _apply_calibration(summary, calibrator)
            summaries.append(summary)
    return summaries
