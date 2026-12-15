"""Fixed, nested cutoffs for straight forecasts. Descriptive only, never a betting rule."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import math
from typing import Hashable, Iterable

from .stat_validation import wilson_interval

VERSION = "straight-threshold-audit-v1"
CUTOFFS = (0.0, 0.70, 0.80, 0.90)
SIDES = "HDA"


@dataclass(frozen=True)
class Pick:
    """One preselected side per event. The outcome can remain unresolved."""
    event: Hashable
    day: str
    probability: float
    odds: float
    result: str


def _number(value, lower, upper):
    return type(value) in (float, int) and lower < value < upper


def _summary(picks, threshold, population):
    counts = Counter(p.result for p in picks)
    decided = [p for p in picks if p.result in {"win", "loss"}]
    wins = counts["win"]
    settled = len(decided) + counts["push"]
    interval = wilson_interval(wins, len(decided))
    # Count one unit for each win, loss and refunded push. Voids and
    # unresolved picks have no stake in this historical illustration.
    gain = sum((Decimal(str(p.odds)) - 1 for p in decided if p.result == "win"), Decimal(0)) - counts["loss"]
    odds = sum((Decimal(str(p.odds)) for p in picks), Decimal(0))
    return dict(threshold=threshold, selected=len(picks), decided=len(decided),
                wins=wins, losses=counts["loss"], pushes=counts["push"], voids=counts["void"],
                unresolved=counts["unresolved"], days=len({p.day for p in decided}),
                hit_rate=wins / len(decided) if decided else None,
                lower=interval["lower"], upper=interval["upper"],
                coverage=len(picks) / population if population else None,
                roi=float(gain / settled) if settled else None,
                mean_odds=float(odds / len(picks)) if picks else None)


def audit_picks(picks: Iterable[Pick], *, population: int) -> dict:
    """Require unique event identities and an explicit pre-filter denominator."""
    picks = list(picks)
    if type(population) is not int or population < len(picks):
        raise ValueError("invalid_population")
    seen = set()
    for p in picks:
        if p.event is None or p.event == "" or p.event in seen:
            raise ValueError("missing_or_duplicate_event")
        seen.add(p.event)
        if (not _number(p.probability, 0, 1) or not _number(p.odds, 1, math.inf)
                or p.result not in {"win", "loss", "push", "void", "unresolved"}
                or not isinstance(p.day, str) or date.fromisoformat(p.day).isoformat() != p.day):
            raise ValueError("invalid_pick")
    return dict(version=VERSION, research_only=True, promotion_allowed=False,
                population=population, eligible=len(picks),
                rows=[_summary([p for p in picks if p.probability >= threshold], threshold, population)
                      for threshold in CUTOFFS])


def _top(probabilities):
    if (set(probabilities) != set(SIDES)
            or not all(_number(p, 0, 1) for p in probabilities.values())
            or not math.isclose(math.fsum(probabilities.values()), 1, rel_tol=1e-10)):
        raise ValueError("invalid_distribution")
    return max(SIDES, key=probabilities.get)


def soccer_audits(forecasts: Iterable[dict], *, population: int) -> dict:
    """Compare fixed screens on identical full-time 1X2 fixtures.

    The agreement screen applies both cutoffs independently. The smaller
    probability is a filter statistic only, never a new forecast.
    """
    groups = {"model": [], "market": [], "agreement_value": []}
    for row in forecasts:
        model, market, odds = row["model"], row["market"], row["odds"]
        side, favorite = _top(model), _top(market)
        if row["actual"] not in (None, "H", "D", "A") or set(odds) != set(SIDES):
            raise ValueError("invalid_fixture")
        if not all(_number(price, 1, math.inf) for price in odds.values()):
            raise ValueError("invalid_prices")
        total = math.fsum(1 / odds[k] for k in SIDES)
        if not all(math.isclose(market[k], (1 / odds[k]) / total, rel_tol=1e-10) for k in SIDES):
            raise ValueError("inconsistent_market")
        event = (row["league"].casefold(), row["date"],
                 *sorted([row["home_team"].casefold(), row["away_team"].casefold()]))
        day = row.get("decision_day", row["date"])

        def add(group, chosen, score):
            result = "unresolved" if row["actual"] is None else "win" if row["actual"] == chosen else "loss"
            groups[group].append(Pick(event, day, score, odds[chosen], result))

        add("model", side, model[side])
        add("market", favorite, market[favorite])
        if side == favorite and Decimal(str(model[side])) * Decimal(str(odds[side])) > 1:
            add("agreement_value", side, min(model[side], market[side]))
    return {name: audit_picks(picks, population=population) for name, picks in groups.items()}
