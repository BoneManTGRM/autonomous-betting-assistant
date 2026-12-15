from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Mapping

from .accuracy_calibration import (
    MARKET_COLUMNS, RAW_PROBABILITY_COLUMNS, SPORT_COLUMNS, apply_calibration,
    brier_score, parse_probability, raw_probability, read_csv_rows, result_from_row,
)
from .ensemble_agreement import BOOKMAKER_COLUMNS, DATA_QUALITY_COLUMNS, NEGATIVE_FLAG_COLUMNS, apply_ensemble_scoring
from .ledger_types import has_clean_audit, is_research_or_learning
from .market_quote import decimal_odds, market_name, number, utc_time
from .odds_lock_tools import has_lock_restriction
from .profit_goal import unit_profit_loss

TIME_COLUMNS = ("locked_at_utc", "locked_at", "pick_time", "pick_time_utc", "entry_time", "prediction_timestamp")
START_COLUMNS = ("event_start_utc", "event_start_time", "start_time", "commence_time", "scheduled_start")
GRADE_TIMES = ("graded_at_utc", "graded_at", "grade_time", "graded_time", "settled_at_utc", "settled_at",
               "result_time", "result_timestamp", "grade_timestamp")
PRICE_COLUMNS = ("decimal_price", "decimal_odds", "odds_at_pick", "odds_decimal", "best_price", "price", "odds",
                 "american_odds", "odds_american", "american_price")
EVENT_IDS = ("event_id", "provider_event_id", "game_id", "fixture_id", "sportsdataio_game_id")
LOCK_IDS = ("proof_id", "proof_hash", "lock_id", "pick_id", "prediction_id")
INPUT_COLUMNS = SPORT_COLUMNS + MARKET_COLUMNS + DATA_QUALITY_COLUMNS + BOOKMAKER_COLUMNS + NEGATIVE_FLAG_COLUMNS


@dataclass(frozen=True)
class WalkForwardFold:
    fold: int
    train_rows: int
    test_rows: int
    selected_rows: int
    wins: int
    losses: int
    pushes: int
    win_rate: float | None
    average_odds: float | None
    roi: float | None
    unit_profit_loss: float
    brier_score: float | None


@dataclass(frozen=True)
class WalkForwardReport:
    status: str
    raw_rows: int
    folds: int
    total_test_rows: int
    total_selected_rows: int
    aggregate_wins: int
    aggregate_losses: int
    aggregate_pushes: int
    aggregate_win_rate: float | None
    aggregate_roi: float | None
    average_fold_roi: float | None
    worst_fold_roi: float | None
    best_fold_roi: float | None
    max_losing_streak: int
    fold_reports: list[WalkForwardFold]
    required_actions: list[str]
    notes: list[str]


@dataclass(frozen=True)
class _Pick:
    locked: datetime
    graded: datetime | None
    events: frozenset[str]
    features: dict[str, Any]
    result: str
    started: datetime | None
    selection: tuple[str, str, str]


def _text(value: Any) -> str:
    return "" if value is None else " ".join(str(value).casefold().split())


def _timestamp(row: Mapping[str, Any], keys: tuple[str, ...]) -> datetime | None:
    supplied = {utc_time(row[key]) for key in keys if _text(row.get(key))}
    if supplied and (None in supplied or len(supplied) != 1):
        raise ValueError("Invalid or conflicting timestamp")
    return next(iter(supplied), None)


def _forecast(row: Mapping[str, Any]) -> float | None:
    # A stored raw forecast takes precedence over a later recalibration.
    if _text(row.get("raw_model_probability")):
        return raw_probability(row)
    values = {parse_probability(row[key]) for key in RAW_PROBABILITY_COLUMNS
              if key != "confidence_probability" and _text(row.get(key))}
    return next(iter(values)) if len(values) == 1 else None


def _price(row: Mapping[str, Any]) -> float | None:
    # Never use a current/closing quote to reconstruct the original price.
    prices = {key: row[key] for key in PRICE_COLUMNS if _text(row.get(key))}
    entries = {number(row[key]) for key in ("entry_odds", "entry_price") if _text(row.get(key))}
    if prices:
        entries.add(decimal_odds(prices))
    price = next(iter(entries)) if len(entries) == 1 else None
    return price if price is not None and price > 1 else None


def _identities(row: Mapping[str, Any], start: datetime | None) -> frozenset[str]:
    events = {"id:" + _text(row[k]) for k in EVENT_IDS if _text(row.get(k))}
    event = _text(row.get("event")) or _text(row.get("event_name"))
    if not event and _text(row.get("home_team")) and _text(row.get("away_team")):
        event = f"{_text(row['away_team'])} at {_text(row['home_team'])}"
    if event and start:
        events.add(f"fixture:{event}|{start.isoformat()}")
    return frozenset(events)


def _prepare(rows: list[Mapping[str, Any]], now: datetime) -> list[_Pick]:
    candidates = []
    repeats: Counter = Counter()
    for raw in rows:
        row = {str(k).strip().lower().replace("-", "_").replace(" ", "_"): v for k, v in raw.items()}
        if len(row) != len(raw):
            continue
        try:
            locked = _timestamp(row, TIME_COLUMNS)
            start = _timestamp(row, START_COLUMNS)
            graded = _timestamp(row, GRADE_TIMES)
            # The original grade, result source and independent verification
            # can have different timestamps. All must precede the next fold.
            label_times = [graded, _timestamp(row, ("verified_at", "verified_at_utc")),
                           _timestamp(row, ("result_available_at", "result_available_at_utc"))]
            latest = max((stamp for stamp in label_times if stamp is not None), default=None)
            if locked is None or any(stamp is not None and not (start or locked) < stamp <= now for stamp in label_times):
                continue
            if graded is not None:
                graded = latest
            if any((_timestamp(row, (key,)) or locked) > locked for key in (
                    "raw_probability_available_at", "prediction_recorded_at", "odds_timestamp",
                    "price_timestamp", "odds_observed_at", "provider_timestamp")):
                continue
        except ValueError:
            continue
        if locked >= now or (start and not locked < start < now):
            continue
        events = _identities(row, start)
        keys = {("lock", _text(row[k])) for k in LOCK_IDS if _text(row.get(k))}
        selection = _text(row.get("prediction")) or _text(row.get("selection")) or _text(row.get("pick"))
        market = market_name(row.get("market_type") or row.get("market"))
        line = _text(row.get("line_point")) or _text(row.get("line"))
        keys.update(("selection", event, market, selection or locked, line) for event in events)
        # Quarantine conflicting copies before filtering by their outcome.
        repeats.update(keys)
        if (_text(row.get("manual_grade"))
                or any("manual" in _text(row.get(k)) for k in ("grade_source", "result_source", "matched_result_source"))
                or any(_text(row.get(k)) not in {"", "true", "1", "yes"} for k in ("outcome_verified", "independently_verified"))
                or _text(row.get("grading_match_status")) not in {"", "matched", "verified"}
                or has_lock_restriction(row) or is_research_or_learning(row) or not has_clean_audit(row)
                or _text(row.get("local_duplicate_copy")) in {"1", "true", "yes"}):
            continue
        result = result_from_row(row)
        probability = _forecast(row)
        price = _price(row)
        if result is None or probability is None or price is None:
            continue
        # Do not pass final grades, CLV, later model outputs, profile accuracy or
        # cached edge through to either the calibration target or the selector.
        features = {k: row[k] for k in INPUT_COLUMNS if _text(row.get(k))}
        for key in DATA_QUALITY_COLUMNS + BOOKMAKER_COLUMNS:
            if key in features:
                features[key] = number(features[key])
        features.update(model_probability=probability, decimal_price=price)
        candidates.append((keys, _Pick(locked, graded, events, features, result, start, (market, selection, line))))
    # A later observation can link two provider IDs that appeared separately
    # in earlier folds. Resolve the transitive identity first, without grades.
    aliases = {}

    def root(key):
        while aliases[key] != key:
            aliases[key] = aliases[aliases[key]]
            key = aliases[key]
        return key

    for _, pick in candidates:
        for key in pick.events:
            aliases.setdefault(key, key)
        if pick.events:
            representative = min(root(key) for key in pick.events)
            for key in pick.events:
                aliases[root(key)] = representative
    ordered = sorted((pick for keys, pick in candidates if all(repeats[k] == 1 for k in keys)),
                     key=lambda pick: (pick.locked, sorted(pick.events), pick.selection))
    return [replace(pick, events=frozenset(root(key) for key in pick.events)) for pick in ordered]


def _unique_events(picks: list[_Pick], seen: set[str]) -> list[_Pick]:
    """Keep the first decision per event, using every supplied event alias."""
    unique = []
    for pick in picks:
        if pick.events.isdisjoint(seen):
            unique.append(pick)
        seen.update(pick.events)
    return unique


def _metrics(rows: list[Mapping[str, Any]]) -> tuple[int, int, int, float | None, float | None, float | None, float]:
    counts = Counter(row["result"] for row in rows)
    wins, losses, pushes = counts["win"], counts["loss"], counts["push"]
    decisions = wins + losses
    profit = sum(unit_profit_loss(row["result"], row["decimal_price"]) for row in rows)
    avg_odds = mean(row["decimal_price"] for row in rows) if rows else None
    return (wins, losses, pushes, wins / decisions if decisions else None, avg_odds,
            profit / decisions if decisions else None, profit)


def _max_losing_streak(rows: list[Mapping[str, Any]]) -> int:
    streak = max_streak = 0
    for row in rows:
        if row["result"] == "loss":
            streak += 1
            max_streak = max(max_streak, streak)
        elif row["result"] == "win":
            streak = 0
    return max_streak


def _select(test: list[_Pick], train: list[_Pick]) -> list[dict[str, Any]]:
    history = [dict(pick.features, result=pick.result) for pick in train]
    calibrated, _ = apply_calibration([pick.features for pick in test], history)
    for row in calibrated:
        row["edge"] = float(row["calibrated_probability"]) - 1 / row["decimal_price"]
    scored = apply_ensemble_scoring(calibrated)
    # Reattach test outcomes only after selection.
    return [dict(row, result=pick.result) for row, pick in zip(scored, test) if row["ensemble_status"] == "ACCEPT"]


def run_walk_forward_backtest_rows(
    rows: list[Mapping[str, Any]],
    *,
    train_size: int = 100,
    test_size: int = 25,
    step_size: int | None = None,
    min_selected_per_fold: int = 1,
) -> WalkForwardReport:
    step = test_size if step_size is None else step_size
    if any(type(size) is not int or size < 1 for size in (train_size, test_size, step)):
        raise ValueError("train_size, test_size and step_size must be positive integers")
    if type(min_selected_per_fold) is not int or min_selected_per_fold < 0:
        raise ValueError("min_selected_per_fold must be a nonnegative integer")
    ordered = _prepare(rows, datetime.now(timezone.utc))
    folds: list[WalkForwardFold] = []
    selected_all: list[Mapping[str, Any]] = []
    seen_test_events: set[str] = set()
    covered_until = train_size
    for start in range(train_size, len(ordered), step):
        # The earliest scheduled window owns each test pick, even if rejected.
        end = min(start + test_size, len(ordered))
        test = _unique_events(ordered[max(start, covered_until):end], seen_test_events)
        covered_until = end
        if not test:
            continue
        cutoff = ordered[start].locked
        held_out = set().union(*(pick.events for pick in test))
        train = []
        if all(pick.events for pick in test):
            train = _unique_events([
                pick for pick in ordered[start - train_size:start]
                if pick.result in {"win", "loss"} and pick.graded is not None and pick.graded < cutoff
                and pick.started is not None and pick.events and pick.events.isdisjoint(held_out)
            ], set())
        selected = _select(test, train)
        wins, losses, pushes, win_rate, avg_odds, roi, profit = _metrics(selected)
        folds.append(WalkForwardFold(
            fold=len(folds),
            train_rows=len(train),
            test_rows=len(test),
            selected_rows=len(selected),
            wins=wins,
            losses=losses,
            pushes=pushes,
            win_rate=None if win_rate is None else round(win_rate, 6),
            average_odds=None if avg_odds is None else round(avg_odds, 6),
            roi=None if roi is None else round(roi, 6),
            unit_profit_loss=round(profit, 6),
            brier_score=brier_score(selected),
        ))
        selected_all.extend(selected)

    wins, losses, pushes, win_rate, _, aggregate_roi, _ = _metrics(selected_all)
    fold_rois = [fold.roi for fold in folds if fold.roi is not None]
    actions: list[str] = []
    if not folds:
        actions.append("Add more historical rows to create at least one walk-forward fold.")
    if aggregate_roi is None or aggregate_roi <= 0:
        actions.append("Aggregate walk-forward ROI is not positive.")
    if wins + losses < 25:
        actions.append("Collect at least 25 selected win or loss decisions.")
    if any(fold.selected_rows < min_selected_per_fold for fold in folds):
        actions.append("One or more folds fell short of the requested ACCEPT count.")
    if any(pick.graded is None or pick.started is None or not pick.events for pick in ordered):
        actions.append("Descriptive only. Supply verifiable event identities and settlement times for every pick.")
    if len(ordered) < len(rows):
        actions.append("Review excluded chronology, duplicates, research-only rows, conflicting grades, forecasts or prices.")
    if any(not fold.train_rows for fold in folds):
        actions.append("Some folds had no independent settled history before prediction.")
    status = "PASS"
    if actions:
        status = "WATCH"
    if not folds:
        status = "FAIL"

    return WalkForwardReport(
        status=status,
        raw_rows=len(rows),
        folds=len(folds),
        total_test_rows=sum(fold.test_rows for fold in folds),
        total_selected_rows=len(selected_all),
        aggregate_wins=wins,
        aggregate_losses=losses,
        aggregate_pushes=pushes,
        aggregate_win_rate=None if win_rate is None else round(win_rate, 6),
        aggregate_roi=None if aggregate_roi is None else round(aggregate_roi, 6),
        average_fold_roi=None if not fold_rois else round(sum(fold_rois) / len(fold_rois), 6),
        worst_fold_roi=None if not fold_rois else round(min(fold_rois), 6),
        best_fold_roi=None if not fold_rois else round(max(fold_rois), 6),
        max_losing_streak=_max_losing_streak(selected_all),
        fold_reports=folds,
        required_actions=actions or ["No immediate action required beyond larger prospective validation."],
        notes=[
            f"Excluded {len(rows) - len(ordered)} of {len(rows)} input rows before constructing windows.",
            "Training uses only earlier settled decisions from other events. Missing settlement times cannot train.",
            "One test decision per identified event, including abstentions. Only ACCEPT selections count toward ROI.",
            "PASS is a diagnostic, never promotion evidence. Use strict offline validation for the 50/100/20 gates.",
            "ROI uses one unit per win or loss and excludes refunded pushes. This is historical analysis only.",
        ],
    )


def run_walk_forward_backtest_csv(path: str | Path, *, train_size: int = 100, test_size: int = 25, step_size: int | None = None, min_selected_per_fold: int = 1) -> WalkForwardReport:
    return run_walk_forward_backtest_rows(read_csv_rows(path), train_size=train_size, test_size=test_size, step_size=step_size, min_selected_per_fold=min_selected_per_fold)


def write_report(report: WalkForwardReport, path: str | Path) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(asdict(report), indent=2, sort_keys=True) + "\n", encoding="utf-8")
