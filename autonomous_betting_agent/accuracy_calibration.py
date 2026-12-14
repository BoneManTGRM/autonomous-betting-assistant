from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from .forecast_csv import read_forecast_csv
from .ledger_types import has_clean_audit, is_research_or_learning
from .value_math import lacks_sports_support
from .probability_bands import band_bounds, decimal_label
from .report_accounting import GRADE_FIELDS

PROBABILITY_COLUMNS = (
    "calibrated_probability",
    "model_probability",
    "probability",
    "confidence_probability",
    "prop_blended_probability",
    "prop_model_probability",
)
RAW_PROBABILITY_COLUMNS = (
    "raw_model_probability",
    "model_probability",
    "probability",
    "confidence_probability",
    "prop_blended_probability",
    "prop_model_probability",
)
CALIBRATED_PROBABILITY_COLUMNS = ("calibrated_probability",)
RESULT_COLUMNS = GRADE_FIELDS
SPORT_COLUMNS = ("sport", "league", "competition")
MARKET_COLUMNS = ("market_type", "market", "market_key", "prop_type", "bet_type")


@dataclass(frozen=True)
class CalibrationBucket:
    bucket_floor: float
    bucket_ceiling: float
    samples: int
    wins: int
    losses: int
    observed_win_rate: float | None
    calibrated_probability: float


@dataclass(frozen=True)
class CalibrationModel:
    global_samples: int
    global_wins: int
    global_losses: int
    global_win_rate: float | None
    shrinkage_strength: float
    bucket_size: float
    min_bucket_samples: int
    buckets: dict[str, CalibrationBucket]


@dataclass(frozen=True)
class CalibrationReport:
    raw_rows: int
    usable_rows: int
    calibrated_rows: int
    global_win_rate: float | None
    average_raw_probability: float | None
    average_calibrated_probability: float | None
    bucket_count: int
    raw_brier_score: float | None
    calibrated_brier_score: float | None
    brier_improvement: float | None
    raw_expected_calibration_error: float | None
    calibrated_expected_calibration_error: float | None
    expected_calibration_error_improvement: float | None
    output_csv: str | None
    notes: list[str]


def _clean_key(value: str) -> str:
    return str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")


def _lookup(row: Mapping[str, Any]) -> dict[str, Any]:
    return {_clean_key(str(key)): value for key, value in row.items()}


def _first(row: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    lookup = _lookup(row)
    for key in keys:
        value = lookup.get(_clean_key(key))
        if value not in (None, ""):
            return value
    return ""


def parse_probability(value: Any) -> float | None:
    """Accept fractions and legacy percentages, respecting an explicit % sign."""
    text = str(value).strip()
    if not re.fullmatch(r"[+]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?(?:\s*%)?", text):
        return None
    try:
        number = Decimal(text.removesuffix("%").strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not 0 <= number <= 100:
        return None
    if text.endswith("%") or number > 1:
        number /= 100
    return float(number)


def parse_result(value: Any) -> str | None:
    if isinstance(value, (int, float)) and value in (0, 1):
        return "win" if value == 1 else "loss"
    text = ("" if value is None else str(value)).strip().lower()
    if text in {"won", "win", "w", "1", "1.0", "true", "correct", "ganó", "gano", "ganada", "victoria", "acierto"}:
        return "win"
    if text in {"lost", "loss", "l", "-1", "-1.0", "0", "0.0", "false", "incorrect", "perdió", "perdio", "perdida", "derrota", "fallo"}:
        return "loss"
    if text in {"push", "void", "tie", "draw", "cancelled", "canceled"}:
        return "push"
    return None


def raw_probability(row: Mapping[str, Any]) -> float | None:
    # A calibrated output is never a replacement for the original prediction.
    return parse_probability(_first(row, RAW_PROBABILITY_COLUMNS))


def result_from_row(row: Mapping[str, Any]) -> str | None:
    """Read exact final grades; contradictory or ambiguous labels fail closed.

    ``status`` can also describe a completed operational state. Only explicit
    completed-state words are ignored; pending or conditional text fails closed.
    Inspect original keys so normalized aliases cannot hide contradictory grades.
    """
    grades: set[str] = set()
    for key, value in row.items():
        column = _clean_key(str(key))
        if column not in RESULT_COLUMNS:
            continue
        if value is None or value == "":
            continue
        grade = parse_result(value)
        if grade is None:
            if column == "status" and str(value).strip().lower() in {"settled", "final", "completed", "closed", "graded"}:
                continue
            return None
        grades.add(grade)
    return next(iter(grades)) if len(grades) == 1 else None


def probability_from_columns(row: Mapping[str, Any], columns: tuple[str, ...]) -> float | None:
    return parse_probability(_first(row, columns))


def _binary_result(row: Mapping[str, Any]) -> int | None:
    result = result_from_row(row)
    if result == "win":
        return 1
    if result == "loss":
        return 0
    return None


def brier_score(rows: list[Mapping[str, Any]], probability_columns: tuple[str, ...] = PROBABILITY_COLUMNS) -> float | None:
    errors: list[float] = []
    for row in rows:
        result = _binary_result(row)
        probability = probability_from_columns(row, probability_columns)
        if result is None or probability is None:
            continue
        errors.append((probability - result) ** 2)
    if not errors:
        return None
    return round(sum(errors) / len(errors), 6)


def expected_calibration_error(rows: list[Mapping[str, Any]], probability_columns: tuple[str, ...] = PROBABILITY_COLUMNS, *, bucket_size: float = 0.05) -> float | None:
    buckets: dict[str, dict[str, float]] = {}
    total = 0
    for row in rows:
        result = _binary_result(row)
        probability = probability_from_columns(row, probability_columns)
        if result is None or probability is None:
            continue
        key = _bucket_key(probability, bucket_size)
        stats = buckets.setdefault(key, {"count": 0.0, "probability_sum": 0.0, "win_sum": 0.0})
        stats["count"] += 1.0
        stats["probability_sum"] += probability
        stats["win_sum"] += float(result)
        total += 1
    if total == 0:
        return None
    error = 0.0
    for stats in buckets.values():
        confidence = stats["probability_sum"] / stats["count"]
        accuracy = stats["win_sum"] / stats["count"]
        error += (stats["count"] / total) * abs(confidence - accuracy)
    return round(error, 6)


def _improvement(before: float | None, after: float | None) -> float | None:
    if before is None or after is None:
        return None
    return round(before - after, 6)


def _bucket_key(probability: float, bucket_size: float) -> str:
    left, right = band_bounds(probability, bucket_size)
    return f"{decimal_label(left, 2)}-{decimal_label(right, 2)}"


def shrink_to_forecast(probability: float, wins: float, samples: int, strength: float) -> float:
    """Use the forecast as the prior, so other bands cannot drag it across 50%."""
    weight = samples / (samples + strength)
    adjusted = probability + weight * (wins / samples - probability)
    return round(max(0.01, min(0.99, adjusted)), 6)


def _bucket_bounds(key: str) -> tuple[float, float]:
    left, right = key.split("-")
    return float(left), float(right)


def _eligible_history(row: Mapping[str, Any]) -> bool:
    # Preserve explicit source exclusions even on legacy offline CSV imports.
    restricted = ("watch_only", "is_demo", "synthetic", "is_synthetic", "is_fixture",
                  "local_duplicate_copy", "report_accounting_quarantined", "fallback_used")
    return (not is_research_or_learning(row) and has_clean_audit(row) and not lacks_sports_support(row)
            and not any(str(row.get(key, "")).strip().lower() in {"1", "true", "yes", "y"} for key in restricted))


def fit_calibration_model(
    rows: list[Mapping[str, Any]],
    *,
    bucket_size: float = 0.05,
    min_bucket_samples: int = 20,
    shrinkage_strength: float = 25.0,
) -> CalibrationModel:
    if not math.isfinite(bucket_size) or bucket_size <= 0 or bucket_size > 0.5:
        raise ValueError("bucket_size must be > 0 and <= 0.5")
    if not math.isfinite(shrinkage_strength) or shrinkage_strength < 0:
        raise ValueError("shrinkage_strength must be finite and non-negative")
    if not isinstance(min_bucket_samples, int) or min_bucket_samples < 1:
        raise ValueError("min_bucket_samples must be a positive integer")
    bucket_stats: dict[str, dict[str, int]] = {}
    global_wins = 0
    global_losses = 0
    for row in rows:
        probability = raw_probability(row)
        result = result_from_row(row)
        if probability is None or result not in {"win", "loss"} or not _eligible_history(row):
            continue
        key = _bucket_key(probability, bucket_size)
        stats = bucket_stats.setdefault(key, {"wins": 0, "losses": 0})
        if result == "win":
            stats["wins"] += 1
            global_wins += 1
        else:
            stats["losses"] += 1
            global_losses += 1

    global_samples = global_wins + global_losses
    global_rate = global_wins / global_samples if global_samples else None
    buckets: dict[str, CalibrationBucket] = {}
    for key, stats in bucket_stats.items():
        wins = stats["wins"]
        losses = stats["losses"]
        samples = wins + losses
        observed = wins / samples if samples else None
        floor, ceiling = _bucket_bounds(key)
        midpoint = (floor + ceiling) / 2
        # This summary is for the midpoint. Application uses the actual forecast.
        calibrated = (shrink_to_forecast(midpoint, wins, samples, shrinkage_strength)
                      if samples >= min_bucket_samples else midpoint)
        buckets[key] = CalibrationBucket(
            bucket_floor=floor,
            bucket_ceiling=ceiling,
            samples=samples,
            wins=wins,
            losses=losses,
            observed_win_rate=None if observed is None else round(observed, 6),
            calibrated_probability=calibrated,
        )

    return CalibrationModel(
        global_samples=global_samples,
        global_wins=global_wins,
        global_losses=global_losses,
        global_win_rate=round(global_rate, 6) if global_rate is not None else None,
        shrinkage_strength=shrinkage_strength,
        bucket_size=bucket_size,
        min_bucket_samples=min_bucket_samples,
        buckets=buckets,
    )


def _scope_key(row: Mapping[str, Any]) -> str:
    sport = str(_first(row, SPORT_COLUMNS)).strip().lower()
    market = str(_first(row, MARKET_COLUMNS)).strip().lower()
    if "|" in sport or "|" in market:
        return ""
    return f"{sport}|{market}" if sport and market else ""


def fit_scoped_calibration_models(
    rows: list[Mapping[str, Any]],
    *,
    bucket_size: float = 0.05,
    min_bucket_samples: int = 20,
    shrinkage_strength: float = 25.0,
    min_scope_samples: int = 50,
) -> dict[str, CalibrationModel]:
    if not isinstance(min_scope_samples, int) or min_scope_samples < 1:
        raise ValueError("min_scope_samples must be a positive integer")
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        if key := _scope_key(row):
            grouped.setdefault(key, []).append(row)
    models = {"__global__": fit_calibration_model(rows, bucket_size=bucket_size, min_bucket_samples=min_bucket_samples, shrinkage_strength=shrinkage_strength)}
    for key, group_rows in grouped.items():
        if len(group_rows) < min_scope_samples:
            continue
        scoped = fit_calibration_model(group_rows, bucket_size=bucket_size, min_bucket_samples=min_bucket_samples,
                                       shrinkage_strength=shrinkage_strength)
        if scoped.global_samples >= min_scope_samples:
            models[key] = scoped
    return models


def calibrate_probability(probability: float | None, model: CalibrationModel) -> tuple[float | None, str, str]:
    if probability is None:
        return None, "missing_probability", ""
    key = _bucket_key(probability, model.bucket_size)
    bucket = model.buckets.get(key)
    if bucket is None:
        return probability, "no_bucket_history", key
    if bucket.samples < model.min_bucket_samples:
        # Full shrinkage to the prior until the configured minimum is met.
        return probability, "low_sample_bucket_shrunk", key
    adjusted = shrink_to_forecast(probability, bucket.wins, bucket.samples, model.shrinkage_strength)
    return adjusted, "bucket_observed_shrunk", key


def apply_calibration(rows: list[Mapping[str, Any]], history_rows: list[Mapping[str, Any]], *, bucket_size: float = 0.05, min_bucket_samples: int = 20, shrinkage_strength: float = 25.0, min_scope_samples: int = 50) -> tuple[list[dict[str, Any]], CalibrationReport]:
    models = fit_scoped_calibration_models(history_rows, bucket_size=bucket_size, min_bucket_samples=min_bucket_samples, shrinkage_strength=shrinkage_strength, min_scope_samples=min_scope_samples)
    global_model = models["__global__"]
    # Only completely unscoped legacy files may pool their observations.
    legacy = not any(_first(row, SPORT_COLUMNS + MARKET_COLUMNS) for row in history_rows)
    output: list[dict[str, Any]] = []
    raw_values: list[float] = []
    calibrated_values: list[float] = []
    for row in rows:
        out = dict(row)
        probability = raw_probability(row)
        if probability is not None:
            raw_values.append(probability)
        scope = _scope_key(row)
        if legacy and not _first(row, SPORT_COLUMNS + MARKET_COLUMNS):
            scope = "__global__"
        model = models.get(scope)
        if model is None and probability is not None:
            calibrated, reason, bucket = probability, "insufficient_scope_history", _bucket_key(probability, bucket_size)
        else:
            calibrated, reason, bucket = calibrate_probability(probability, model or global_model)
        # Full float round-trip precision is necessary at calibration boundaries.
        out["raw_model_probability"] = "" if probability is None else str(probability)
        out["calibrated_probability"] = "" if calibrated is None else str(calibrated)
        out["calibration_reason"] = reason
        out["calibration_bucket"] = bucket
        out["calibration_scope"] = scope if model else "unadjusted"
        out["calibration_samples"] = str(model.global_samples if model else 0)
        if calibrated is not None:
            calibrated_values.append(calibrated)
        output.append(out)

    raw_brier = brier_score(output, RAW_PROBABILITY_COLUMNS)
    calibrated_brier = brier_score(output, CALIBRATED_PROBABILITY_COLUMNS)
    raw_ece = expected_calibration_error(output, RAW_PROBABILITY_COLUMNS, bucket_size=bucket_size)
    calibrated_ece = expected_calibration_error(output, CALIBRATED_PROBABILITY_COLUMNS, bucket_size=bucket_size)
    report = CalibrationReport(
        raw_rows=len(rows),
        usable_rows=global_model.global_samples,
        calibrated_rows=sum(1 for row in output if row.get("calibrated_probability") not in (None, "")),
        global_win_rate=global_model.global_win_rate,
        average_raw_probability=None if not raw_values else round(sum(raw_values) / len(raw_values), 6),
        average_calibrated_probability=None if not calibrated_values else round(sum(calibrated_values) / len(calibrated_values), 6),
        bucket_count=len(global_model.buckets),
        raw_brier_score=raw_brier,
        calibrated_brier_score=calibrated_brier,
        brier_improvement=_improvement(raw_brier, calibrated_brier),
        raw_expected_calibration_error=raw_ece,
        calibrated_expected_calibration_error=calibrated_ece,
        expected_calibration_error_improvement=_improvement(raw_ece, calibrated_ece),
        output_csv=None,
        notes=[
            "Each supported bucket shrinks toward the original forecast. Thin or missing history preserves that forecast.",
            "Sport and market must match. Only unscoped legacy files use pooled history.",
            "Scores describe graded input rows. Independent evaluation requires separate, earlier training results.",
        ],
    )
    return output, report


def read_csv_rows(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        return read_forecast_csv(handle)


def write_csv_rows(rows: list[Mapping[str, Any]], path: str | Path) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row.keys()})
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def write_report(report: CalibrationReport, path: str | Path) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(asdict(report), indent=2, sort_keys=True) + "\n", encoding="utf-8")
