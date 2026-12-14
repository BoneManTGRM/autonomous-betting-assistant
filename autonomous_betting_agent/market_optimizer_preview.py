from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from typing import Any, Mapping, Sequence

from autonomous_betting_agent.row_normalizer import safe_text
from .market_quote import (
    SUPPORTED_MARKETS, TRUE, decimal_odds, market_name, number, numeric_input_present,
    probability, review_quote, selection_key, utc_time,
)
from .report_accounting import GRADE_FIELDS, INPUT_FIELD, NET_FIELDS, SETTLED, _amount, accounting_result
from .report_public_quality import first_value
from .security import MAX_CSV_COLUMNS, MAX_CSV_ROWS, MAX_UPLOAD_BYTES, escape_csv_formula_value

SCHEMA_VERSION = "market_optimizer_preview_v1"
PREVIEW_ONLY = "PREVIEW ONLY"
PLAYABLE_VALUE = "PLAYABLE VALUE"
WATCH_ONLY = "WATCH ONLY"
WAIT_FOR_BETTER_ODDS = "WAIT FOR BETTER ODDS"
NO_PLAY = "NO BET"
LOW = "LOW"
MEDIUM = "MEDIUM"
HIGH = "HIGH"
DO_NOT_USE = "DO NOT USE"
FORBIDDEN = "FORBIDDEN"

CHAIN_EVENT_LIMIT = 24
MIN_EDGE = 0.02
MIN_EV = 0.05
SEGMENT_REASONS = ("low historical win rate", "negative CLV segment", "negative historical return")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(value: Any) -> str:
    return safe_text(value)


def _safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_safe(v) for v in value]
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return str(value)
    return value


def _canonical(value: Any) -> str:
    return json.dumps(_safe(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def stable_hash(prefix: str, value: Any, length: int = 24) -> str:
    return f"{prefix}_{hashlib.sha256(_canonical(value).encode('utf-8')).hexdigest()[:length]}"


def parse_csv_text(csv_text: str | None) -> list[dict[str, str]]:
    """Reject ambiguous headers and ragged rows instead of dropping restrictions."""
    if csv_text and len(csv_text.encode("utf-8")) > MAX_UPLOAD_BYTES:
        raise ValueError("CSV byte limit")
    text = (csv_text or "").lstrip("\ufeff").strip()
    if not text:
        return []
    try:
        reader = csv.reader(io.StringIO(text), strict=True)
        fields = [key.strip().lower() for key in next(reader)]
        if len(fields) > MAX_CSV_COLUMNS or not all(fields) or len(fields) != len(set(fields)):
            raise ValueError("CSV header")
        rows = []
        for values in reader:
            if not values:
                continue
            if len(rows) >= MAX_CSV_ROWS or len(values) != len(fields):
                raise ValueError(f"CSV row {reader.line_num}")
            rows.append(dict(zip(fields, (value.strip() for value in values))))
        return rows
    except (csv.Error, StopIteration) as error:
        raise ValueError("CSV") from error


def csv_from_rows(rows: Sequence[Mapping[str, Any]]) -> str:
    row_list = [dict(row) for row in rows or []]
    fieldnames: list[str] = []
    for row in row_list:
        for key in row:
            if str(key) not in fieldnames:
                fieldnames.append(str(key))
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    if fieldnames:
        writer.writeheader()
        for row in row_list:
            writer.writerow({field: row.get(field, "") for field in fieldnames})
    return output.getvalue()


def safe_float(value: Any) -> float | None:
    text = _text(value).replace(",", "")
    parsed = number(text.removesuffix("%"))
    return parsed / 100 if text.endswith("%") and parsed is not None else parsed


def implied_probability(dec_odds: float | None) -> float | None:
    if dec_odds is None or dec_odds <= 1:
        return None
    return 1.0 / dec_odds


def market_type(row: Mapping[str, Any]) -> str:
    return market_name(first_value(row, "market_type", "market", "bet_type", "selected_market", "type"))


def event_key(row: Mapping[str, Any]) -> str:
    # A generated ID from a display label cannot verify an observed price.
    return first_value(row, "event_id", "manual_event_id", "provider_event_id", "game_id", "match_id")


def selection(row: Mapping[str, Any]) -> str:
    return first_value(row, "selection", "pick", "prediction", "selected_pick", "outcome")


def sportsbook(row: Mapping[str, Any]) -> str:
    return first_value(row, "sportsbook", "book", "bookmaker", "site") or "unknown"


def calibrated_probability(row: Mapping[str, Any]) -> float | None:
    if numeric_input_present(row.get("calibrated_probability")) or numeric_input_present(row.get("calibrated_prob")):
        return _probability_aliases(row, "calibrated_probability", "calibrated_prob")
    return raw_model_probability(row)


def raw_model_probability(row: Mapping[str, Any]) -> float | None:
    return _probability_aliases(row, "model_probability", "model_prob")


def _probability_aliases(row: Mapping[str, Any], *keys: str) -> float | None:
    values = [probability(row[k]) for k in keys if numeric_input_present(row.get(k))]
    if not values or any(v is None or not math.isclose(v, values[0], rel_tol=1e-12) for v in values):
        return None
    return values[0]


def fair_odds(prob: float | None) -> float | None:
    if prob is None or prob <= 0:
        return None
    return round(1.0 / prob, 6) if math.isfinite(1.0 / prob) else None


def min_playable_odds(prob: float | None, margin: float = MIN_EDGE) -> float | None:
    return _price_target(prob, margin, None, None)


def _price_target(prob: float | None, margin: float, raw: float | None, quote: float | None) -> float | None:
    if prob is None or not math.isfinite(prob) or not math.isfinite(margin) or prob <= max(margin, 0):
        return None
    # Work from decimal fractions. Binary division can otherwise turn a
    # qualifying 1.75 at 60% into a requirement of 1.750001.
    estimate = Fraction(str(prob))
    inclusive = max(1 / (estimate - Fraction(str(margin))), (1 + Fraction(str(MIN_EV))) / estimate)
    # A raw model that differs from the calibrated one also needs positive edge.
    strict = 1 / Fraction(str(raw)) if raw and raw < prob else 0
    increments = max(math.ceil(inclusive * 1_000_000), math.floor(strict * 1_000_000) + 1)
    try:
        target = increments / 1_000_000
    except OverflowError:
        return None
    # Finer prices such as American -150 can meet both gates before rounding up.
    if quote is not None and quote < target:
        price = Fraction(str(quote))
        if price >= inclusive and price > strict:
            return quote
    return target


def ev(prob: float | None, dec_odds: float | None) -> float | None:
    if prob is None or dec_odds is None:
        return None
    return round(prob * dec_odds - 1.0, 6)


def odds_band(dec_odds: float | None) -> str:
    if dec_odds is None:
        return "missing"
    if dec_odds < 1.5:
        return "under_1_50"
    if dec_odds < 2.0:
        return "1_50_to_1_99"
    if dec_odds < 3.0:
        return "2_00_to_2_99"
    return "3_00_plus"


def is_stale(row: Mapping[str, Any]) -> bool:
    text = " ".join(_text(row.get(key)).lower() for key in ("stale", "line_status", "market_status", "status", "notes"))
    return any(_text(row.get(k)).lower() in TRUE for k in ("stale", "stale_line")) or any(
        token in text for token in ("stale", "closed", "suspended")
    )


def _segment_key(row: Mapping[str, Any]) -> tuple[str, ...]:
    kind, book = market_type(row), sportsbook(row).lower()
    return (_text(row.get("sport")).lower(), _text(row.get("league")).lower(),
            "" if kind == "unknown" else kind, "" if book == "unknown" else book)


def _index_history(markets: Sequence[Mapping[str, Any]],
                   history: Sequence[Mapping[str, Any]]) -> dict[tuple[str, ...], dict[str, Any]]:
    """Aggregate each requested segment once, preserving omitted fields as wildcards."""
    groups: dict[tuple[str, ...], list[Mapping[str, Any]]] = {_segment_key(row): [] for row in markets}
    # At most 16 combinations of specified/omitted fields, usually just
    # sport + market + book with or without a league.
    masks = {tuple(map(bool, key)) for key in groups}
    for row in history:
        values = _segment_key(row)
        # A blank field in the history can yield the same projection for
        # several masks. Count that observation only once per group.
        keys = {tuple(v if enabled else "" for v, enabled in zip(values, mask)) for mask in masks}
        for key in keys:
            if key in groups:
                groups[key].append(row)
    return {key: _segment_statistics(matches) for key, matches in groups.items()}


def historical_segment_risk(row: Mapping[str, Any], history_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not history_rows:
        return _segment_statistics(())
    return _index_history([row], history_rows)[_segment_key(row)]


def _history_rate(value: Any) -> Decimal | None:
    text = _text(value)
    parsed = number(text.removesuffix("%"))
    if parsed is None:
        return None
    return Decimal(str(parsed)) / (100 if text.endswith("%") else 1)


def _segment_statistics(matches: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    wins = losses = clv_count = 0
    clv_sum = roi_sum = Decimal(0)
    net = None
    for row in matches:
        if _text(row.get("report_accounting_quarantined")).lower() in TRUE:
            continue
        if row.get(INPUT_FIELD) or any(_text(row.get(k)) for k in GRADE_FIELDS):
            result = accounting_result(row)
            grade = result["result_status"]
            if result["report_accounting_quarantined"] or grade not in SETTLED:
                continue
            wins += grade == "WIN"
            losses += grade == "LOSS"
            profit = result["profit_units"]
        else:
            # The input form also accepts historical metrics without a grade.
            profit, _, invalid = _amount(row, NET_FIELDS)
            if invalid:
                continue
        if profit is not None:
            net = (net or Decimal(0)) + Decimal(str(profit))
        roi = _history_rate(row.get("roi"))
        if roi is not None:
            roi_sum += roi
        clv = _history_rate(first_value(row, "clv", "closing_line_value"))
        if clv is not None:
            clv_sum += clv
            clv_count += 1
    sample = wins + losses
    win_rate = wins / sample if sample else None
    avg_clv = float(clv_sum / clv_count) if clv_count else None
    # A percentage cannot be added to a unit profit. Keep ROI-only histories
    # useful for direction when no amounts are available.
    profit_sum = number(net) if net is not None else None
    negative_return = (net if net is not None else roi_sum) < 0
    reasons = []
    risk_score = 0.0
    if sample >= 5 and win_rate is not None and win_rate < 0.45:
        risk_score += 0.25
        reasons.append("low historical win rate")
    if avg_clv is not None and avg_clv < 0:
        risk_score += 0.2
        reasons.append("negative CLV segment")
    if negative_return:
        risk_score += 0.2
        reasons.append("negative historical return")
    return {
        "sample_size": sample, "win_rate": round(win_rate, 6) if win_rate is not None else None,
        "avg_clv": round(avg_clv, 6) if avg_clv is not None else None,
        "profit_sum": round(profit_sum, 6) if profit_sum is not None else None,
        "segment_risk_score": round(risk_score, 6), "segment_risk_reasons": reasons,
    }


def _retain_segment_risk(row: Mapping[str, Any], segment: Mapping[str, Any],
                         blockers: list[str]) -> Mapping[str, Any]:
    """A fresh review without a history file must not erase original risk."""
    if not numeric_input_present(row.get("segment_risk_score")):
        return segment
    score = number(row["segment_risk_score"])
    if score is None or not 0 <= score <= 1:
        blockers.append("invalid source segment risk")
        return segment
    if score < segment["segment_risk_score"] or (score == segment["segment_risk_score"] and segment["sample_size"]):
        return segment
    sample = number(row.get("segment_sample_size", 0))
    if sample is None or sample < 0 or not sample.is_integer():
        blockers.append("invalid source segment sample size")
        return segment
    # Only our predefined explanations can be carried into subscriber text.
    supplied = row.get("segment_risk_reasons")
    reasons = [reason for reason in SEGMENT_REASONS
               if isinstance(supplied, (list, tuple, str)) and reason in supplied]
    return {**segment, "sample_size": int(sample), "segment_risk_score": score,
            "segment_risk_reasons": reasons}


def score_market_row(row: Mapping[str, Any], history_rows: Sequence[Mapping[str, Any]] | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    return _score_market_row(row, historical_segment_risk(row, history_rows or []), now or datetime.now(timezone.utc))


def _score_market_row(row: Mapping[str, Any], segment: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    dec = decimal_odds(row)
    implied = implied_probability(dec)
    model_prob = raw_model_probability(row)
    selected_prob = calibrated_probability(row)
    raw_edge = round(model_prob - implied, 6) if model_prob is not None and implied is not None else None
    cal_edge = round(selected_prob - implied, 6) if selected_prob is not None and implied is not None else None
    row_ev = ev(selected_prob, dec)
    fair = fair_odds(selected_prob)
    target = _price_target(selected_prob, MIN_EDGE, model_prob, dec)
    mtype = market_type(row)
    stale = is_stale(row)
    unsupported = mtype not in SUPPORTED_MARKETS
    missing_context = selected_prob is None or dec is None or not selection(row)
    scored = {
        "event_id": event_key(row), "event": first_value(row, "event", "matchup", "game"),
        "sport": _text(row.get("sport")), "league": _text(row.get("league")),
        "sportsbook": sportsbook(row), "market_type": mtype, "selection": selection(row),
        "decimal_odds": dec, "model_probability": model_prob, "calibrated_probability": selected_prob,
        "calibrated_edge": cal_edge, "ev": row_ev,
    }
    evidence, blockers = review_quote(row, scored, now)
    segment = _retain_segment_risk(row, segment, blockers)
    stale |= any("fresh price" in reason for reason in blockers)
    supplied_minimum = row.get("minimum_playable_odds")
    if numeric_input_present(supplied_minimum):
        minimum = number(supplied_minimum)
        if minimum is None or minimum <= 1:
            blockers.append("invalid minimum price")
        elif target is not None:
            target = max(target, minimum)
    # Never upgrade a declined or watch-only source when rescoring an import.
    source_action = ""
    for key in ("final_action", "source_action", "final_recommendation", "personal_action", "agent_decision", "final_decision"):
        supplied = _text(row.get(key)).upper().replace("_", " ")
        if supplied in {"RESEARCH WATCH", "WATCHLIST", "WATCHLIST / VERIFY PRICE"}:
            supplied = WATCH_ONLY
        if supplied in {"MANUALLY VERIFIED INPUT / PLAYABLE VALUE", "VERIFIED CANDIDATE / PLAYABLE VALUE"}:
            supplied = PLAYABLE_VALUE
        if supplied and supplied not in {PLAYABLE_VALUE, "BET"}:
            source_action = supplied
            if supplied not in {WATCH_ONLY, "WATCH", WAIT_FOR_BETTER_ODDS}:
                break
    if source_action and source_action not in {PLAYABLE_VALUE, "BET", WATCH_ONLY, "WATCH", WAIT_FOR_BETTER_ODDS}:
        blockers.append("source declined this selection")
    duplicate = _text(row.get("duplicate_quote")).lower() in TRUE
    if duplicate:
        blockers.append("duplicate sportsbook quote")
    if _text(row.get("unsupported_market")).lower() in TRUE:
        blockers.append("source rejected market")
    if model_prob is not None and implied is not None and model_prob <= implied:
        blockers.append("raw model does not support price")
    source_risks = {_text(row[k]).upper().replace("_", " ") for k in ("risk_level", "risk_class", "risk_label")
                    if _text(row.get(k))}
    if DO_NOT_USE in source_risks:
        blockers.append("source risk exclusion")
    if _text(row.get("blockers")) not in {"", "[]", "()"} and source_action != WAIT_FOR_BETTER_ODDS:
        blockers.append("unresolved source blockers")
    has_hard_block = bool(blockers or missing_context or unsupported or stale or segment["segment_risk_score"] >= 0.4)
    if missing_context:
        blockers.append("missing probability, odds, or selection")
    if unsupported:
        blockers.append("unsupported market type")
    if stale:
        blockers.append("stale or unavailable market")
    if row_ev is not None and row_ev <= 0:
        blockers.append("non-positive calibrated EV")
    if target is not None and dec is not None and dec < target:
        blockers.append("price below minimum playable odds")
    if segment["segment_risk_score"] >= 0.4:
        blockers.append("historical segment risk")

    market_quality = 0.0
    if row_ev is not None:
        market_quality += max(min(row_ev, 0.25), -0.25)
    if cal_edge is not None:
        market_quality += max(min(cal_edge, 0.2), -0.2)
    if selected_prob is not None:
        market_quality += min(selected_prob * 0.25, 0.2)
    market_quality -= segment["segment_risk_score"]
    if stale:
        market_quality -= 0.4
    if unsupported:
        market_quality -= 0.2
    if missing_context:
        market_quality -= 0.4
    market_quality = round(market_quality, 6)

    if has_hard_block:
        action = NO_PLAY
    elif blockers or source_action == WAIT_FOR_BETTER_ODDS:
        action = WAIT_FOR_BETTER_ODDS
    elif source_action in {WATCH_ONLY, "WATCH"}:
        action = WATCH_ONLY
    elif row_ev is not None and row_ev >= MIN_EV and selected_prob is not None and selected_prob >= 0.52:
        action = PLAYABLE_VALUE
    elif row_ev is not None and row_ev > 0:
        action = WATCH_ONLY
    else:
        action = NO_PLAY

    if action == PLAYABLE_VALUE and selected_prob is not None and selected_prob >= 0.62 and market_quality >= 0.1:
        risk_level = LOW
    elif action in (PLAYABLE_VALUE, WATCH_ONLY) and market_quality >= 0:
        risk_level = MEDIUM
    else:
        risk_level = HIGH

    if source_risks - {LOW, MEDIUM}:
        risk_level = HIGH
    elif MEDIUM in source_risks and risk_level == LOW:
        risk_level = MEDIUM

    stake_fraction = 0.0
    if action == PLAYABLE_VALUE and row_ev is not None and dec is not None and dec > 1:
        kelly = row_ev / (dec - 1)
        stake_fraction = max(0.0, min(kelly * 0.25, 0.03))

    return {
        "market_id": stable_hash("market", row, 16),
        "duplicate_quote": duplicate,
        **scored,
        **evidence,
        "implied_probability": round(implied, 6) if implied is not None else None,
        "raw_edge": raw_edge,
        "fair_odds": fair,
        "minimum_playable_odds": target,
        "needed_odds": target if action == WAIT_FOR_BETTER_ODDS else None,
        "odds_band": odds_band(dec),
        "market_quality_score": market_quality,
        "segment_risk_score": segment["segment_risk_score"],
        "segment_sample_size": segment["sample_size"],
        "segment_risk_reasons": list(segment["segment_risk_reasons"]),
        "stale_line": stale,
        "unsupported_market": unsupported,
        "blockers": blockers,
        "final_action": action,
        "risk_level": risk_level,
        "suggested_stake_fraction": round(stake_fraction, 6),
        "chain_eligible": action == PLAYABLE_VALUE and risk_level in (LOW, MEDIUM),
        "why_value": explain_value(row, selected_prob, dec, row_ev, cal_edge),
        "why_fail": explain_failure(blockers, risk_level, segment),
        "mode": PREVIEW_ONLY,
    }


def explain_value(row: Mapping[str, Any], prob: float | None, dec: float | None, row_ev: float | None, edge: float | None) -> str:
    parts = []
    if row_ev is not None and row_ev > 0:
        parts.append(f"positive EV {row_ev:.3f}")
    if edge is not None and edge > 0:
        parts.append(f"market edge {edge:.3f}")
    if prob is not None and dec is not None:
        parts.append(f"estimated probability {prob:.3f} vs decimal odds {dec:.3f}")
    return "; ".join(parts) or "No value case confirmed in preview."


def explain_failure(blockers: Sequence[str], risk_level: str, segment: Mapping[str, Any]) -> str:
    parts = list(blockers or [])
    if risk_level == HIGH:
        parts.append("high preview risk")
    for reason in segment.get("segment_risk_reasons") or []:
        parts.append(str(reason))
    return "; ".join(dict.fromkeys(parts)) or "Could fail if model probability is miscalibrated or market price moves against the pick."


def contract_key(row: Mapping[str, Any]) -> tuple[str, ...]:
    """Price comparisons require the same participant, side, stat and exact line."""
    # Optional display fields must not create a separate price history for
    # a selection that already names the participant.
    fields = ("event_id", "sport", "market_type", "line")
    if row["market_type"] == "player_prop":
        fields += ("player", "prop_name")
    elif row["market_type"] == "team_total":
        fields += ("team",)
    return tuple(_text(row.get(k)).casefold() for k in fields) + (selection_key(row),)


def _exclude(row: dict[str, Any], reason: str) -> None:
    row["blockers"].append(reason)
    row.update(final_action=NO_PLAY, chain_eligible=False, suggested_stake_fraction=0.0, why_fail=reason)


def reconcile_quotes(rows: Sequence[dict[str, Any]]) -> None:
    """Apply updates before ranking so an older price cannot survive a worse replacement."""
    by_book = defaultdict(list)
    for row in rows:
        by_book[contract_key(row), sportsbook(row).casefold()].append(row)
    current = defaultdict(list)
    for (contract, _), offers in by_book.items():
        timed = [(utc_time(r["price_timestamp"]), r) for r in offers if r["price_timestamp"]]
        if len(timed) != len(offers):
            for _, offer in timed:
                _exclude(offer, "cannot order sportsbook quotes with a missing timestamp")
            continue
        latest = max(stamp for stamp, _ in timed)
        newest = []
        for timestamp, offer in timed:
            if timestamp != latest:
                _exclude(offer, "superseded sportsbook quote")
            else:
                newest.append(offer)
        # A replayed duplicate has a zero stake and a declined action. It
        # still participates in ordering and matching the actual receipt.
        receipts = {(r["decimal_odds"], r["model_probability"], r["calibrated_probability"],
                     r["event_start_utc"], r["expires_at_utc"], r["minimum_playable_odds"],
                     r["segment_risk_score"]) for r in newest}
        newest = [r for r in newest if not r["duplicate_quote"]]
        if not newest:
            continue
        if len(receipts) > 1 or len({(r["final_action"], r["risk_level"]) for r in newest}) > 1:
            for offer in newest:
                _exclude(offer, "conflicting simultaneous sportsbook quotes")
            continue
        for offer in newest[1:]:
            offer["duplicate_quote"] = True
            _exclude(offer, "duplicate sportsbook quote")
        if newest[0]["final_action"] != NO_PLAY:
            current[contract].append(newest[0])
    for offers in current.values():
        if len({(r["event_start_utc"], r["model_probability"], r["calibrated_probability"]) for r in offers}) > 1:
            for offer in offers:
                _exclude(offer, "inconsistent event start or model across books")


def _offer_rank(row: Mapping[str, Any]) -> tuple:
    # Reported EV is rounded for display. Keep close quotes in the same
    # order across the single, sportsbook and synthetic chain previews.
    price = row.get("decimal_odds")
    prob = row.get("calibrated_probability")
    expected = prob * price - 1 if prob is not None and price is not None else row.get("ev")
    quality = row.get("market_quality_score")
    return (row.get("final_action") == PLAYABLE_VALUE, expected if expected is not None else -math.inf,
            quality if quality is not None else -math.inf, price or 0)


def group_best_books(scored_rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups = defaultdict(list)
    for row in scored_rows:
        if row["final_action"] != NO_PLAY:
            groups[contract_key(row)].append(row)
    best = []
    for rows in groups.values():
        top = max(rows, key=lambda item: (item["final_action"] == PLAYABLE_VALUE, item["decimal_odds"], _offer_rank(item)))
        best.append({
            **{k: top.get(k) for k in ("event_id", "market_type", "selection", "line", "player", "prop_name",
                                      "team", "market_id", "price_timestamp", "expires_at_utc", "final_action")},
            "best_sportsbook": top["sportsbook"], "best_decimal_odds": top["decimal_odds"],
            "book_count": len({sportsbook(r).casefold() for r in rows}),
        })
    return sorted(best, key=contract_key)


def build_avoid_list(scored_rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in scored_rows or []:
        key = (str(row.get("sport") or "unknown"), str(row.get("league") or "unknown"), str(row.get("market_type") or "unknown"), str(row.get("sportsbook") or "unknown"))
        bucket = buckets.setdefault(key, {"sport": key[0], "league": key[1], "market_type": key[2], "sportsbook": key[3], "row_count": 0, "blocked_count": 0, "negative_ev_count": 0, "stale_count": 0, "unsupported_count": 0, "reasons": set()})
        bucket["row_count"] += 1
        if row.get("final_action") == NO_PLAY:
            bucket["blocked_count"] += 1
        if row.get("ev") is not None and float(row.get("ev") or 0) <= 0:
            bucket["negative_ev_count"] += 1
            bucket["reasons"].add("negative or zero EV")
        if row.get("stale_line"):
            bucket["stale_count"] += 1
            bucket["reasons"].add("stale line")
        if row.get("unsupported_market"):
            bucket["unsupported_count"] += 1
            bucket["reasons"].add("unsupported market")
        for blocker in row.get("blockers") or []:
            bucket["reasons"].add(str(blocker))
    output = []
    for bucket in buckets.values():
        row_count = int(bucket["row_count"] or 0)
        blocked_ratio = bucket["blocked_count"] / row_count if row_count else 0
        if blocked_ratio >= 0.5 or bucket["negative_ev_count"] or bucket["stale_count"] or bucket["unsupported_count"]:
            output.append({**{key: value for key, value in bucket.items() if key != "reasons"}, "blocked_ratio": round(blocked_ratio, 6), "avoid_reasons": sorted(bucket["reasons"])})
    return sorted(output, key=lambda row: (row["blocked_ratio"], row["negative_ev_count"], row["stale_count"]), reverse=True)


def chain_preview(scored_rows: Sequence[Mapping[str, Any]], max_legs: int = 3) -> list[dict[str, Any]]:
    # O(n³) on an unbounded scan is prohibitive. Keep the highest-EV option
    # per event and explicitly limit this non-actionable illustration.
    best_by_event = {}
    for row in scored_rows:
        if row.get("chain_eligible") and row.get("final_action") == PLAYABLE_VALUE:
            key = _text(row.get("event_id")).casefold()
            if key and (key not in best_by_event or _offer_rank(row) > _offer_rank(best_by_event[key])):
                best_by_event[key] = row
    eligible = sorted(best_by_event.values(), key=_offer_rank, reverse=True)[:CHAIN_EVENT_LIMIT]
    chains: list[dict[str, Any]] = []
    for leg_count in (2, 3):
        if leg_count > max_legs:
            continue
        for combo in itertools.combinations(eligible, leg_count):
            event_ids = [str(row.get("event_id")) for row in combo]
            correlated = len(set(event_ids)) != len(event_ids)
            combined_odds = 1.0
            combined_prob = 1.0
            combined_ev: float | None = None
            for row in combo:
                combined_odds *= float(row.get("decimal_odds") or 1.0)
                combined_prob *= float(row.get("calibrated_probability") or 0.0)
            if combined_prob and combined_odds:
                combined_ev = round(combined_prob * combined_odds - 1.0, 6)
            blockers = []
            if correlated:
                blockers.append("correlated event legs")
            if combined_ev is None or combined_ev <= 0:
                blockers.append("non-positive combined EV")
            if any(row.get("risk_level") == HIGH for row in combo):
                blockers.append("high-risk leg")
            if leg_count == 3 and combined_prob < 0.18:
                blockers.append("combined probability too low")
            if blockers:
                risk_class = DO_NOT_USE
            elif leg_count == 2 and combined_prob >= 0.32:
                risk_class = MEDIUM
            elif leg_count == 2:
                risk_class = HIGH
            else:
                risk_class = HIGH
            chains.append({
                "chain_id": stable_hash("chain", [leg.get("market_id") for leg in combo], 16),
                "pricing_source": "synthetic product, independent legs assumed",
                "actionable": False,
                "quote_status": "watch only; exact combined quote and joint model required",
                "leg_count": leg_count,
                "events": event_ids,
                "markets": [row.get("market_type") for row in combo],
                "selections": [row.get("selection") for row in combo],
                "sportsbooks": [row.get("sportsbook") for row in combo],
                "combined_decimal_odds": round(combined_odds, 6),
                "combined_probability": round(combined_prob, 6),
                "combined_ev": combined_ev,
                "risk_class": risk_class,
                "blockers": blockers,
                "final_action": "CHAIN PREVIEW" if not blockers else DO_NOT_USE,
                "mode": PREVIEW_ONLY,
            })
    return sorted(chains, key=lambda row: (row.get("final_action") == "CHAIN PREVIEW", float(row.get("combined_ev") or -999)), reverse=True)[:50]


def marco_mode(scored_rows: Sequence[Mapping[str, Any]], avoid_rows: Sequence[Mapping[str, Any]], chains: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    playable = [row for row in scored_rows if row.get("final_action") == PLAYABLE_VALUE]
    watch = [row for row in scored_rows if row.get("final_action") in (WATCH_ONLY, WAIT_FOR_BETTER_ODDS)]
    return {
        "mode": "MARCO MODE PREVIEW",
        "client_safe": True,
        "best_plays": sanitize_client_rows(playable[:10]),
        "watchlist": sanitize_client_rows(watch[:10]),
        "avoid_list": sanitize_client_rows(avoid_rows[:10]),
        "chain_preview": sanitize_client_rows([row for row in chains if row.get("final_action") == "CHAIN PREVIEW"][:5]),
        "private_diagnostics_included": False,
        "api_keys_included": False,
        "profit_guarantee": False,
    }


def sanitize_client_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    allowed = {
        "event",
        "sport",
        "league",
        "sportsbook",
        "market_type",
        "selection",
        "decimal_odds", "price_timestamp", "expires_at_utc", "event_start_utc",
        "line", "team", "player", "prop_name", "verification_method",
        "calibrated_probability",
        "calibrated_edge",
        "ev",
        "fair_odds",
        "minimum_playable_odds",
        "needed_odds",
        "risk_level",
        "risk_class",
        "final_action",
        "why_value",
        "why_fail",
        "avoid_reasons",
        "pricing_source", "actionable", "quote_status",
        "combined_decimal_odds",
        "combined_probability",
        "combined_ev",
        "leg_count",
        "selections",
    }
    return [{key: _safe(value) for key, value in dict(row).items() if key in allowed} for row in rows or []]


def build_market_optimizer_preview(
    workspace_id: str | None = None,
    market_rows: Sequence[Mapping[str, Any]] | None = None,
    history_rows: Sequence[Mapping[str, Any]] | None = None,
    bankroll: float | None = None,
) -> dict[str, Any]:
    markets = [dict(row) for row in market_rows or []]
    history = [dict(row) for row in history_rows or []]
    now = datetime.now(timezone.utc)
    segments = _index_history(markets, history)
    scored = [_score_market_row(row, segments[_segment_key(row)], now) for row in markets]
    reconcile_quotes(scored)
    scored.sort(key=_offer_rank, reverse=True)
    best_books = group_best_books(scored)
    avoid = build_avoid_list(scored)
    chains = chain_preview(scored)
    action_counts = Counter(row.get("final_action") for row in scored)
    risk_counts = Counter(row.get("risk_level") for row in scored)
    playable = [row for row in scored if row.get("final_action") == PLAYABLE_VALUE]
    bank = bankroll if bankroll is not None else 1000.0
    for row in scored:
        row["suggested_stake_units"] = round(float(row.get("suggested_stake_fraction") or 0.0) * bank, 6)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": _now(),
        "workspace_id": _text(workspace_id) or "default",
        "mode": PREVIEW_ONLY,
        "market_row_count": len(markets),
        "history_row_count": len(history),
        "playable_count": action_counts.get(PLAYABLE_VALUE, 0),
        "watch_count": action_counts.get(WATCH_ONLY, 0),
        "wait_count": action_counts.get(WAIT_FOR_BETTER_ODDS, 0),
        "no_play_count": action_counts.get(NO_PLAY, 0),
        "low_risk_count": risk_counts.get(LOW, 0),
        "medium_risk_count": risk_counts.get(MEDIUM, 0),
        "high_risk_count": risk_counts.get(HIGH, 0),
        "best_single": playable[0] if playable else None,
        "market_hunter_rows": scored,
        "best_book_rows": best_books,
        "avoid_list": avoid,
        "chain_builder_rows": chains,
        "chain_event_limit": CHAIN_EVENT_LIMIT,
        "marco_mode": marco_mode(scored, avoid, chains),
        "safety_gates": {
            "live_wager_execution": FORBIDDEN,
            "sportsbook_login": FORBIDDEN,
            "money_movement": FORBIDDEN,
            "automatic_proof_mutation": FORBIDDEN,
            "automatic_model_mutation": FORBIDDEN,
            "api_key_exposure": FORBIDDEN,
            "profit_guarantee": FORBIDDEN,
        },
        "preview_only": True,
        "files_written": 0,
        "live_changes": 0,
    }
    report["optimizer_id"] = stable_hash("market_optimizer", {"workspace_id": workspace_id, "rows": scored}, 24)
    report["optimizer_hash"] = stable_hash("market_optimizer_hash", {key: value for key, value in report.items() if key != "generated_at_utc"}, 32)
    return report


def build_market_optimizer_preview_from_text(workspace_id: str | None = None, market_csv_text: str | None = None, history_csv_text: str | None = None, bankroll: float | None = None) -> dict[str, Any]:
    return build_market_optimizer_preview(workspace_id, parse_csv_text(market_csv_text), parse_csv_text(history_csv_text), bankroll)


def export_market_optimizer_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report), sort_keys=True, indent=2)


def _export_rows(rows: Sequence[Mapping[str, Any]]) -> str:
    return csv_from_rows([
        {key: escape_csv_formula_value(value) if isinstance(value, str) else value for key, value in row.items()}
        for row in rows
    ])


def export_market_hunter_csv(report: Mapping[str, Any]) -> str:
    return _export_rows(report.get("market_hunter_rows") or [])


def export_best_books_csv(report: Mapping[str, Any]) -> str:
    return _export_rows(report.get("best_book_rows") or [])


def export_avoid_list_csv(report: Mapping[str, Any]) -> str:
    return _export_rows(report.get("avoid_list") or [])


def export_chain_builder_csv(report: Mapping[str, Any]) -> str:
    return _export_rows(report.get("chain_builder_rows") or [])


def export_marco_mode_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report.get("marco_mode") or {}), sort_keys=True, indent=2)


def export_market_optimizer_manifest_json(report: Mapping[str, Any]) -> str:
    manifest = {key: report.get(key) for key in ("schema_version", "workspace_id", "optimizer_id", "optimizer_hash", "generated_at_utc", "market_row_count", "history_row_count", "playable_count", "watch_count", "wait_count", "no_play_count", "preview_only", "files_written", "live_changes")}
    return json.dumps(_safe(manifest), sort_keys=True, indent=2)
