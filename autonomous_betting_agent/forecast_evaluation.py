"""Paired forecast errors and an observation-only replay for eligible locks."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from statistics import fmean

from .accuracy_calibration import shrink_to_forecast
from .probability_bands import band_bounds

MIN_SCOPE_EVENTS = 50
MIN_BAND_EVENTS = 20
PRIOR_WEIGHT = 25
BAND_WIDTH = 0.10

Event = tuple[str, str, datetime]


@dataclass(frozen=True)
class Forecast:
    event: Event
    market: str
    locked: datetime
    graded: datetime | None
    probability: float
    implied: float
    outcome: int

    @property
    def scope(self) -> tuple[str, str]:
        return self.event[0], self.market

    @property
    def band(self) -> tuple:
        return self.scope, band_bounds(self.probability, BAND_WIDTH)[0]


def _paired_scores(pairs: list[tuple[Forecast, float]]) -> dict:
    """Mean squared errors within events, then the mean over events."""
    groups = defaultdict(list)
    for item, estimate in pairs:
        groups[item.event].append((item, estimate))
    scores = []
    for group in groups.values():
        scores.append((
            fmean((item.probability - item.outcome) ** 2 for item, _ in group),
            fmean((item.implied - item.outcome) ** 2 for item, _ in group),
            fmean((estimate - item.outcome) ** 2 for item, estimate in group),
        ))
    return {
        "rows": len(pairs), "events": len(groups),
        "model": fmean(s[0] for s in scores) if scores else None,
        "price": fmean(s[1] for s in scores) if scores else None,
        "candidate": fmean(s[2] for s in scores) if scores else None,
    }


def _replay(records: list[Forecast]) -> dict:
    """Incorporate results only as they become available, never at lock time.

    Each event contributes one mean outcome per sport, market and band. When
    another selection settles later, update that event's contribution from then
    on. A valid result follows its event start, so no lock sees its own event.
    """
    dated = [item for item in records if item.graded is not None]
    results = sorted(dated, key=lambda item: item.graded)
    scopes = defaultdict(set)
    events = defaultdict(dict)
    totals = defaultdict(float)
    pairs = []
    cursor = 0
    for current in sorted(dated, key=lambda item: item.locked):
        while cursor < len(results) and results[cursor].graded < current.locked:
            past = results[cursor]
            cursor += 1
            scopes[past.scope].add(past.event)
            band = past.band
            wins, count = events[band].get(past.event, (0, 0))
            previous = wins / count if count else 0
            wins += past.outcome
            count += 1
            events[band][past.event] = wins, count
            totals[band] += wins / count - previous

        band = current.band
        count = len(events[band])
        if len(scopes[current.scope]) >= MIN_SCOPE_EVENTS and count >= MIN_BAND_EVENTS:
            estimate = shrink_to_forecast(current.probability, totals[band], count, PRIOR_WEIGHT)
            pairs.append((current, estimate))
    return {"dated": len(dated), **_paired_scores(pairs)}


def evaluate_forecasts(records: list[Forecast], buckets: list[dict]) -> dict:
    """Compute descriptive and replay metrics without fitting or saving a model."""
    grouped = defaultdict(list)
    for item in records:
        grouped[item.scope].append(item)
    segments = []
    for (sport, market), group in sorted(grouped.items()):
        segments.append({
            "sport": sport, "market": market, "rows": len(group),
            "events": len({item.event for item in group}),
            "expected": fmean(item.probability for item in group),
            "observed": fmean(item.outcome for item in group),
            "model": fmean((item.probability - item.outcome) ** 2 for item in group),
            "price": fmean((item.implied - item.outcome) ** 2 for item in group),
        })
    paired = _paired_scores([(item, item.probability) for item in records])
    return {
        "expected": fmean(item.probability for item in records) if records else None,
        "observed": fmean(item.outcome for item in records) if records else None,
        "ece": (sum(abs(b["gap"]) * b["sample_size"] for b in buckets) / len(records)
                if records else None),
        "event_brier": paired["model"], "event_price_brier": paired["price"],
        "segments": segments, "replay": _replay(records),
    }
