"""Observation-only scoring of recorded Odds Lock probabilities.

The digest covers the original model probability, decimal price and selection,
but neither the result nor the event ID. Never substitute a later probability.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from .forecast_evaluation import BAND_WIDTH, Forecast, evaluate_forecasts
from .hit_rate_audit import Pick, audit_picks
from .ledger_types import has_clean_audit, is_research_or_learning
from .local_calibration import brier_score, calibration_buckets, odds_band_summary
from .market_quote import SUPPORTED_MARKETS, TRUE, market_name, number, utc_time
from .odds_lock_tools import bookmaker_or_source, has_lock_restriction, proof_hash, proof_id_from_hash
from .report_accounting import GRADE_FIELDS, accounting_result
from .row_normalizer import safe_text
from .value_math import odds_source_verified


def _key(value: Any) -> str:
    return " ".join(safe_text(value).casefold().split())


def _ledger(row: Mapping[str, Any]) -> str:
    ledger = _key(row.get("ledger_type"))
    return "official" if ledger == "official_plus_ev_future_only" else ledger


def _check_lock(row: Mapping[str, Any], start: datetime | None, now: datetime) -> str:
    excluded_flags = ("is_demo", "demo", "demo_data", "is_demo_data", "synthetic", "synthetic_fixture",
                      "is_synthetic", "is_fixture", "fallback_used", "report_accounting_quarantined")
    if (_ledger(row) not in {"official", "client", "all_high_confidence"}
            or is_research_or_learning(row) or not has_clean_audit(row)
            or _key(row.get("audit_status")) not in {"", "pass", "ok", "verified", "clean"}
            or any(_key(row.get(k)) in {"quarantine", "review", "research", "test", "demo", "learning_only"}
                   for k in ("proof_type", "row_type", "proof_source_type", "source_type", "source_mode"))
            or any(_key(row.get(k)) in TRUE for k in excluded_flags)):
        return "ledger"
    if (_key(row.get("local_duplicate_copy")) in TRUE
            or _key(row.get("proof_id")).startswith("local-import-")):
        return "copy"
    if (has_lock_restriction(row)
            or any(_key(row.get(k)) in {"false", "0", "0.0", "no", "n", "off"}
                   for k in ("provider_verified", "current_provider_verified", "sports_analysis_supported"))
            or _key(row.get("proof_status")) not in {"", "locked_before_start"}):
        return "blocked"
    if (not all(safe_text(row.get(k)) for k in ("sport", "event", "market_type", "prediction"))
            or not bookmaker_or_source(row)):
        return "identity"
    digest = proof_hash(row)
    if safe_text(row.get("proof_hash")) != digest or safe_text(row.get("proof_id")) != proof_id_from_hash(digest):
        return "digest"
    locked = utc_time(row.get("locked_at_utc"))
    if (locked is None or start is None or not locked < start < now
            or (safe_text(row.get("event_start_time")) and utc_time(row["event_start_time"]) != start)):
        return "chronology"
    # Odds Lock stores fractions. Do not reinterpret 1.2 as 1.2% or use mutable aliases.
    probability = number(row.get("model_probability"))
    price = number(row.get("decimal_price"))
    if (probability is None or not 0 < probability < 1 or price is None or price <= 1
            or not odds_source_verified(row, price)):
        return "values"
    return ""


def _straight(row: Mapping[str, Any], market: str) -> bool:
    if market not in SUPPORTED_MARKETS or (number(row.get("leg_count")) or 0) > 1:
        return False
    if any(_key(row.get(k)) in TRUE for k in ("is_parlay", "is_chain", "is_combo", "is_multi_leg")):
        return False
    if any(safe_text(row.get(k)) for k in ("parlay_id", "chain_id", "combo_id", "leg_ids")):
        return False
    for field in ("kind", "analysis_type", "ticket_type", "bet_type", "row_type"):
        label = _key(row.get(field)).replace("_", " ").replace("-", " ")
        if re.search(r"\b(parlay|chain|combo|accumulator|sgp|(?:multi|[2-9]|\d{2,}) *legs?)\b", label):
            return False
    return True


def _first_straights(checked) -> tuple[int, set[int]]:
    """Choose before grading. Mutable provider IDs cannot split a protected event."""
    first = {}
    ids = Counter()
    for index, (row, (event, market, _), reason) in enumerate(checked):
        if reason or not _straight(row, market):
            continue
        proof = safe_text(row["proof_id"])
        ids[proof] += 1
        rank = (utc_time(row["locked_at_utc"]), proof)
        if event not in first or rank < first[event][0]:
            first[event] = rank, index
    # Quarantine colliding proof IDs without promoting the next lock.
    return len(first), {index for (_, proof), index in first.values() if ids[proof] == 1}


def _target_result(row: Mapping[str, Any], grade: str, bad_time: bool) -> str:
    if not bad_time:
        if grade in {"WIN", "LOSS"}:
            return grade.lower()
        if grade == "PUSH":
            # Accounting groups refunds. Only an explicit push counts as staked.
            refunds = {_key(row.get(field)) for field in GRADE_FIELDS} & {"void", "push"}
            if len(refunds) == 1:
                return refunds.pop()
    return "unresolved"


def review_calibration(
    rows: Iterable[Mapping[str, Any]], *, ledger: str = "all", now: datetime | None = None,
) -> dict[str, Any]:
    """Score all eligible rows and separately audit the earliest straight per event."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Review time requires a time zone")
    checked = []
    counts = Counter()
    for row in rows:
        start = utc_time(row.get("event_start_utc"))
        reason = _check_lock(row, start, now)
        # Only fields covered by the lock are used. Count repeats before looking at
        # outcomes or filtering a ledger so neither can select a favorable repeat.
        event = (_key(row.get("sport")), _key(row.get("event")), start)
        selection = (event, market_name(row.get("market_type")), _key(row.get("prediction")))
        if not reason:
            counts[selection] += 1
        if ledger == "all" or _ledger(row) == ledger:
            checked.append((row, selection, reason))

    population, selected = _first_straights(checked)
    picks = []
    decisions = []
    sample = []
    baseline = []
    events = set()
    forecasts = []
    manual_grades = 0
    missing_grade_times = 0
    for index, (row, selection, reason) in enumerate(checked):
        event, market, _ = selection
        evidence = {}
        _, _, start = event
        if not reason and counts[selection] > 1:
            reason = "repeat"
        if not reason:
            # Use current explicit outcomes, never inferred profit or an old report snapshot.
            receipt = accounting_result({k: row[k] for k in GRADE_FIELDS if k in row})
            grade = receipt["result_status"]
            graded_at = utc_time(row.get("graded_at_utc"))
            bad_time = bool(safe_text(row.get("graded_at_utc"))) and (graded_at is None or not start < graded_at <= now)
            if index in selected:
                # Repeats were quarantined above, even across ledgers. Keep
                # unresolved first picks visible without substituting another.
                picks.append(Pick(event, utc_time(row["locked_at_utc"]).date().isoformat(),
                                  number(row["model_probability"]), number(row["decimal_price"]),
                                  _target_result(row, grade, bad_time)))
            if "conflicting_result_fields" in receipt["report_accounting_issues"]:
                reason = "conflict"
            elif grade not in {"WIN", "LOSS"}:
                reason = "unresolved"
            elif bad_time:
                reason = "grade_time"
            else:
                price = number(row["decimal_price"])
                probability = number(row["model_probability"])
                outcome = int(grade == "WIN")
                forecasts.append(Forecast(event, market, utc_time(row["locked_at_utc"]), graded_at,
                                          probability, 1 / price, outcome))
                evidence = {"grade": grade, "forecast": probability, "implied": 1 / price,
                            "error": (probability - outcome) ** 2}
                sample.append({"grade": grade, "model_probability": probability, "decimal_price": price})
                baseline.append({"grade": grade, "model_probability": 1 / price})
                events.add(event)
                missing_grade_times += graded_at is None
                manual_grades += (_key(row.get("settlement_method")) == "owner_manual"
                                  or _key(row.get("grade_confidence")) == "manual"
                                  or bool(safe_text(row.get("manual_grade"))))
        decisions.append({"proof_id": safe_text(row.get("proof_id")), "event": safe_text(row.get("event")),
                          "reason": reason or "included", **evidence})

    buckets = calibration_buckets(sample, BAND_WIDTH)
    return {
        "as_of": now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "ledger": ledger,
        "rows": len(decisions), "scored": len(sample), "events": len(events),
        "decisions": decisions, "missing_grade_times": missing_grade_times, "manual_grades": manual_grades,
        "exclusions": dict(Counter(d["reason"] for d in decisions if d["reason"] != "included")),
        "brier": brier_score(sample), "price_brier": brier_score(baseline),
        "target_audit": audit_picks(picks, population=population),
        "buckets": buckets, **evaluate_forecasts(forecasts, buckets),
        "odds_bands": [band for band in odds_band_summary(sample) if band["sample_size"]],
    }
