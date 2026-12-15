"""A pre-specified offline challenger. No live scoring, storage or promotion API."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import groupby
from statistics import fmean
from typing import Any, Sequence

import numpy as np

from .offline_learning_validation import (
    MIN_HOLDOUT_DAYS, MIN_HOLDOUT_EVENTS, MIN_TRAIN_EVENTS, Observation, _event_days, _metrics, _paired_uncertainty,
)

VERSION = "sport-market-offset-logistic-v2"
# No imputation. A feature needs complete training coverage and variation.
CONTEXT = ("opponent_strength", "recent_form", "rest_days", "travel_distance_km",
           "injury_count", "lineup_confirmed", "source_disagreement")
EXTRA = {
    "baseball": ("starter_rating", "bullpen_workload", "weather_wind_kph"),
    "basketball": ("pace", "expected_minutes"),
    "tennis": ("surface_rating",),
    "soccer": ("weather_wind_kph",),
    "football": ("weather_wind_kph",),
    "mma": ("short_notice_days",),
}


def _logit(p):
    p = np.clip(p, 1e-12, 1 - 1e-12)
    return np.log(p) - np.log1p(-p)


def _sigmoid(x):
    return np.exp(-np.logaddexp(0, -x))


def _features(row: Observation) -> dict[str, float]:
    values = {}
    for name, value, _when, _source in row.features:
        if isinstance(value, (int, float)) and abs(value) < 1e100:
            values[name] = float(value)
    if row.market_probability is not None:
        values["market_logit_delta"] = float(_logit(row.market_probability) - _logit(row.raw_probability))
    return values


def _fit(train: Sequence[Observation], test: Sequence[Observation]):
    """Event-weighted logistic regression with raw log-odds offset and L2=1.

    Fit the entire transform on past observations. A constant or duplicate
    column contains no further information. No data-derived tuning parameters.
    """
    counts = Counter(r.event_id for r in train)
    if len(counts) < MIN_TRAIN_EVENTS or {r.outcome for r in train} != {0, 1}:
        return [], {"reason": "insufficient diverse training events"}
    weights = np.array([1 / counts[r.event_id] for r in train])
    offset = _logit([r.raw_probability for r in train])
    target = np.array([r.outcome for r in train])
    views = [_features(r) for r in train]
    columns = [np.ones(len(train))]
    transforms = {}
    names = ("market_logit_delta",) + CONTEXT + EXTRA.get(train[0].sport.casefold(), ())
    for name in names:
        if not all(name in view for view in views):
            continue
        values = np.array([view[name] for view in views])
        center = np.average(values, weights=weights)
        scale = np.sqrt(np.average((values - center) ** 2, weights=weights))
        if scale <= 1e-10:
            continue
        scaled = (values - center) / scale
        if any(np.allclose(scaled, old) or np.allclose(scaled, -old) for old in columns):
            continue
        columns.append(scaled)
        transforms[name] = (float(center), float(scale))
    if len(counts) < 20 * len(columns):
        return [], {"reason": "need 20 distinct training events per coefficient"}
    x = np.column_stack(columns)
    beta = np.zeros(len(columns))

    def objective(b):
        z = offset + x @ b
        return weights @ (np.logaddexp(0, z) - target * z) + b @ b / 2

    for _ in range(80):
        p = _sigmoid(offset + x @ beta)
        grad = x.T @ (weights * (p - target)) + beta
        if np.max(np.abs(grad)) < 1e-7:
            break
        curvature = x.T @ ((weights * p * (1 - p))[:, None] * x) + np.eye(len(beta))
        step = np.linalg.solve(curvature, grad)
        before = objective(beta)
        for halving in range(25):
            updated = beta - step / 2**halving
            if objective(updated) <= before:
                beta = updated
                break
        else:
            return [], {"reason": "line search failed"}
    else:
        return [], {"reason": "fit did not converge"}
    predictions = []
    for row in test:
        view = _features(row)
        if not transforms.keys() <= view.keys():
            continue
        vector = [1] + [(view[name] - mean) / sd for name, (mean, sd) in transforms.items()]
        prob = float(_sigmoid(_logit(row.raw_probability) + beta @ vector))
        predictions.append((row, prob))
    return predictions, {"train_events": len(counts), "transforms": transforms,
                         "coefficients": dict(zip(["intercept", *transforms], beta.tolist()))}


def _matched(pairs):
    rows = [r for r, _ in pairs]
    return {"raw": _metrics(rows, [r.raw_probability for r in rows]),
            "incumbent": _metrics(rows, [r.baseline_probability for r in rows]),
            "shadow": _metrics(rows, [p for _, p in pairs])}


def _scope(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.sport, row.market_type].append(row)
    return grouped


def sport_challenger(train, development, holdout, *, fitted: bool, clean: bool) -> dict[str, Any]:
    """Walk forward on development only. Freeze training for the final test."""
    report = {"version": VERSION, "mode": "SHADOW_ONLY", "promotion_allowed": False,
              "status": "INSUFFICIENT_EVIDENCE", "eligible_holdout_rows": len(holdout),
              "rollback": "Discard challenger. The frozen incumbent remains unchanged."}
    if not fitted:
        return report
    scopes = _scope(train)
    tested = _scope(holdout)
    comparisons = []
    final = []
    enough = True
    for (sport, market), test in sorted(tested.items()):
        history = scopes[sport, market]
        pairs, fit = _fit(history, test)
        final.extend(pairs)
        scores = _matched(pairs)
        days = _event_days(row for row, _ in pairs)
        blocks = len(set(days.values()))
        if (len(days) < MIN_HOLDOUT_EVENTS or {r.outcome for r, _ in pairs} != {0, 1}
                or blocks < MIN_HOLDOUT_DAYS
                or any(scores['shadow'][k] > scores['incumbent'][k] for k in ("brier", "log_loss"))):
            enough = False
        comparisons.append({"sport": sport, "market": market, "fit": fit, "holdout_rows": len(test),
                            "scored_rows": len(pairs), "decision_day_blocks": blocks, "scores": scores})
    # Expanding monthly development windows. Never admit a partial event or
    # an outcome whose verification was unavailable at the first decision.
    dev_pairs = []
    history = list(train)
    for _, group in groupby(development, key=lambda r: (r.decision_time.year, r.decision_time.month)):
        window = list(group)
        cutoff = min(r.recorded for r in window)
        excluded = {r.event_id for r in window}
        excluded.update(r.event_id for r in history if r.label_available >= cutoff)
        available = _scope(r for r in history if r.event_id not in excluded)
        for key, targets in _scope(window).items():
            pairs, _ = _fit(available[key], targets)
            dev_pairs.extend(pairs)
        history.extend(window)
    covered = [(r, p) for r, p in final if r.market_probability is not None]
    rows = [r for r, _ in covered]
    candidate = [p for _, p in covered]
    market = [r.market_probability for r in rows]
    intervals = {name: _paired_uncertainty(rows, candidate, values) for name, values in (
        ("incumbent", [r.baseline_probability for r in rows]), ("raw", [r.raw_probability for r in rows]),
        ("market", market))}
    matched = _matched(covered)
    if (clean and enough and len(covered) == len(holdout) and rows
            and matched["shadow"]["ece_10_bins"] <= matched["incumbent"]["ece_10_bins"] + .005
            and all(ci["blocks"] >= MIN_HOLDOUT_DAYS and ci["brier_delta_ci95"][1] < 0
                    and ci["log_loss_delta_ci95"][1] < 0 for ci in intervals.values())):
        report["status"] = "INDEPENDENT_REPLICATION_REQUIRED"
    report.update(scopes=comparisons, holdout=_matched(final), scored_rows=len(final),
                  development_walk_forward={**_matched(dev_pairs), "rows": len(dev_pairs), "total": len(development)},
                  matched_market={**matched, "market": _metrics(rows, market), "rows": len(covered),
                                  "paired_deltas": intervals})
    return report


def _streak_bounds(batches):
    """Exact bounds over all orderings within simultaneous grade batches."""
    # A run can span the trailing losses of one mixed batch, any all-loss
    # batches and the leading losses of the next mixed batch.
    trailing = upper = 0
    for wins, losses in batches:
        upper = max(upper, trailing + losses)
        trailing = losses if wins else trailing + losses

    # Find the smallest feasible maximum. Fill earlier gaps before putting
    # any losses after the last win, minimizing the tail carried forward.
    low, high = 0, upper
    while low < high:
        cap = (low + high) // 2
        tail = 0
        for wins, losses in batches:
            tail = max(0, tail + losses - cap * wins)
            if tail > cap:
                low = cap + 1
                break
        else:
            high = cap
    return low, upper


def economic_summary(rows: Sequence[Observation]) -> dict[str, Any]:
    """Separate forecast coverage and economics of recorded straight decisions.

    Use the supplied decision snapshot, one flat unit per priced recommendation.
    The path is ordered by result verification. Simultaneous results are netted.
    """
    selected = [r for r in rows if r.recommended is True]
    priced = [r for r in selected if r.entry is not None]
    clv = [r.entry / r.close - 1 for r in priced if r.close is not None]
    balance = high = drawdown = 0
    batches = []
    for _, group in groupby(sorted(priced, key=lambda r: r.label_available), key=lambda r: r.label_available):
        batch = list(group)
        balance += sum(r.entry * r.outcome - 1 for r in batch)
        high = max(high, balance)
        drawdown = max(drawdown, high - balance)
        wins = sum(r.outcome for r in batch)
        batches.append((wins, len(batch) - wins))
    low, high = _streak_bounds(batches)
    known = sum(r.recommended is not None for r in rows)
    return {"rows": len(rows), "unknown_decisions": len(rows) - known,
            "recommendations": len(selected), "abstentions": known - len(selected),
            "recommendation_coverage": len(selected) / len(rows) if rows and known == len(rows) else None,
            "priced_recommendations": len(priced), "priced_events": len({r.event_id for r in priced}),
            "unit_roi": balance / len(priced) if priced else None, "mean_price_clv": fmean(clv) if clv else None,
            "clv_rows": len(clv), "max_drawdown_units": drawdown if priced else None,
            "max_losing_streak": high if priced and low == high else None,
            "max_losing_streak_bounds": [low, high] if priced else None,
            "path_order": "verified_at, simultaneous results netted for drawdown and all tie orders for streaks",
            "win_rate": fmean(r.outcome for r in priced) if priced else None}


def monitoring(train, holdout):
    """Describe incumbent drift and coverage on all eligible straight decisions."""
    def summary(rows):
        return _metrics(rows, [r.baseline_probability for r in rows])

    groups = defaultdict(list)
    for row in holdout:
        for dimension, key in (("sport", row.sport), ("league", row.league or "unavailable"),
                               ("market", row.market_type), ("month", row.decision_time.strftime("%Y-%m")),
                               ("probability_decile", str(min(9, int(row.baseline_probability * 10))))):
            groups[dimension, key].append(row)
    before, after = summary(train), summary(holdout)
    shifts = {}
    if before and after:
        shifts = {k: after[k] - before[k] for k in ("brier", "log_loss", "calibration_bias", "ece_10_bins")}
    return {"incumbent_training": before, "incumbent_holdout": after,
            "descriptive_shift": shifts, "regression_observed": any(shifts.get(k, 0) > 0 for k in ("brier", "log_loss")),
            "raw_equals_market_rows": sum(r.market_probability is not None
                                          and abs(r.raw_probability - r.market_probability) < 1e-6 for r in holdout),
            "features_available": dict(Counter(name for r in holdout for name, *_ in r.features)),
            "holdout_groups": [{"dimension": dimension, "key": key, "scores": summary(rows),
                                "economics": economic_summary(rows)} for (dimension, key), rows in sorted(groups.items())]}
