"""Common pre-event quote checks for optimizer, subscriber previews and exports."""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from math import isfinite
from typing import Any, Mapping

from .report_accounting import GRADE_FIELDS, SETTLED, _grade
from .report_display_contract import LINE_FIELDS, _selection_tokens, canonical_market_row
from .report_public_quality import first_value, has_exact_market_line, is_manual_verified_input, normalize_side
from .row_normalizer import safe_text

QUOTE_POLICY_VERSION = "verification_gate_v5_current_quote"
MIN_EDGE = 0.02
MIN_EV = 0.05
MIN_PROBABILITY = 0.52
MAX_AGE = timedelta(minutes=15)
START_FIELDS = ("event_start_utc", "commence_time", "start_time", "scheduled_start")
PRICE_TIMES = ("price_timestamp", "provider_timestamp", "odds_timestamp", "verified_timestamp", "captured_at_utc")
HANDICAP = re.compile(r"(?<![\d.])[+-]\d+(?:\.\d+)?(?![\w.])")
PARTICIPANT_PREFIX = {
    "moneyline": re.compile(r"^(?:money ?line|ml)\b[ :]*"),
    "spread": re.compile(r"^(?:point spread|spread|handicap)\b[ :]*"),
    "run_line": re.compile(r"^(?:run ?line|puck line)\b[ :]*"),
}
SUPPORTED_MARKETS = {"moneyline", "spread", "run_line", "total", "team_total", "player_prop"}
MARKET_ALIASES = {
    "winner": "moneyline", "game_total": "total", "spreads": "spread",
    "h2h": "moneyline", "ml": "moneyline", "ganador": "moneyline", "money_line": "moneyline",
    "handicap": "spread", "point_spread": "spread", "totals": "total", "over_under": "total",
    "prop": "player_prop", "props": "player_prop", "puck_line": "run_line",
}
QUOTE_FIELDS = (
    "source_mode", "manual_attestation", "verification_method", "provider", "provider_event_id",
    "provider_verified", "price_timestamp", "event_start_utc", "expires_at_utc", "model_probability_source",
    "line", "player", "prop_name", "team", "sports_analysis_supported",
    "segment_risk_score", "segment_sample_size", "segment_risk_reasons",
)
TRUE = {"true", "1", "yes", "y", "verified", "confirmed", "attested", "matched", "pass"}


def number(value: Any) -> float | None:
    try:
        text = safe_text(value)
        if "_" in text:  # Python numeric literal separators are ambiguous in a quote.
            return None
        parsed = float(text)
    except (ValueError, OverflowError):
        return None
    return parsed if isfinite(parsed) else None


def numeric_input_present(value: Any) -> bool:
    """Keep explicitly invalid numeric cells such as NaN distinct from blanks."""
    return value is not None and bool(str(value).strip())


def decimal_odds(row: Mapping[str, Any]) -> float | None:
    """Accept one consistent quote across supplied decimal and American prices."""
    aliases = ("decimal_odds", "decimal_price", "odds_decimal", "odds_at_pick", "current_price",
               "verified_price", "quote_price", "best_price", "price", "odds")
    # A leading "+" denotes American odds. Reading "+150" as a 150.0
    # decimal return manufactures an enormous, unsupported market edge.
    if any(isinstance(row.get(k), str) and row[k].strip().startswith("+") for k in aliases):
        return None
    prices = [number(row[k]) for k in aliases if numeric_input_present(row.get(k))]
    if any(price is None or price <= 1 or price != prices[0] for price in prices):
        return None
    # A six-place rendering is allowed alongside the original American
    # price. Rounding that rendering upward must never improve the quote.
    american_price = None
    for key in ("american_odds", "odds_american", "american_price"):
        if not numeric_input_present(row.get(key)):
            continue
        american = number(row[key])
        if american is None or abs(american) < 100:
            return None
        value = Decimal(str(american))
        converted = float(1 + (value / 100 if value > 0 else 100 / abs(value)))
        if converted <= 1 or (prices and round(prices[0], 6) != round(converted, 6)):
            return None
        if american_price is not None and american_price != converted:
            return None
        american_price = converted
    if american_price is not None:
        prices.append(american_price)
    return min(prices) if prices else None


def probability(value: Any) -> float | None:
    """Use fractions or explicitly marked percentages, never confidence labels."""
    text = safe_text(value)
    parsed = number(text.removesuffix("%"))
    if parsed is not None and text.endswith("%"):
        # Convert before binary division so 52.06% and 0.5206 reconcile across books.
        parsed = float(Decimal(str(parsed)) / 100)
    return parsed if parsed is not None and 0 < parsed < 1 else None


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


def minimum_price(row: Mapping[str, Any], selected: float | None, raw: float | None,
                  price: float | None, blockers: list[str]) -> float | None:
    """Apply the same full-precision value policy at ranking and publication."""
    target = _price_target(selected, MIN_EDGE, raw, price)
    supplied = row.get("minimum_playable_odds")
    if numeric_input_present(supplied):
        minimum = number(supplied)
        if minimum is None or minimum <= 1:
            blockers.append("invalid minimum price")
        elif target is not None:
            target = max(target, minimum)
    return target


def utc_time(value: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(safe_text(value).replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


def market_name(value: Any) -> str:
    name = safe_text(value).lower().replace(" ", "_").replace("-", "_")
    return MARKET_ALIASES.get(name, name) or "unknown"


def _flag(row: Mapping[str, Any], *keys: str) -> bool:
    return any(safe_text(row.get(key)).lower() in TRUE for key in keys)


def _denied(row: Mapping[str, Any], *keys: str) -> bool:
    return any(safe_text(row.get(k)) and safe_text(row[k]).lower() not in TRUE for k in keys)


def _contradicts(row: Mapping[str, Any], expected: str, *keys: str) -> bool:
    return any(safe_text(row.get(k)) and safe_text(row[k]).casefold() != expected.casefold() for k in keys)


def selection_key(row: Mapping[str, Any]) -> str:
    """Make explicit and embedded lines comparable without conflating participants."""
    selection = _selection_tokens(row.get("selection"))
    if row["market_type"] in {"total", "team_total", "player_prop"}:
        return normalize_side(selection)
    if row["market_type"] in PARTICIPANT_PREFIX:
        participant = PARTICIPANT_PREFIX[row["market_type"]].sub("", selection)
        return re.sub(r"\(\s*\)", "", HANDICAP.sub("", participant)).strip()
    return selection


def _market_issues(row: Mapping[str, Any], scored: Mapping[str, Any],
                   canonical: Mapping[str, Any], fields: Mapping[str, Any], *, require_sport: bool = True) -> list[str]:
    reasons = []
    kind, book, event_id = scored["market_type"], scored["sportsbook"], scored["event_id"]
    required = ("event", "event_id", "selection", "sportsbook") + (("sport",) if require_sport else ())
    if any(safe_text(scored[k]).lower() in {"", "unknown", "-", "no pick", "unavailable"} for k in required):
        reasons.append("event, explicit event ID, sport, selection and sportsbook required")
    if (_contradicts(row, event_id, "event_id", "manual_event_id", "verified_event_id", "matched_event_id",
                     "quote_event_id", "provider_event_id", "game_id", "match_id")
            or _contradicts(row, book, "bookmaker", "book", "verified_book", "provider_book", "quote_book", "site")
            or _contradicts(row, scored["selection"], "verified_selection", "provider_selection", "quote_selection")
            or canonical.get("report_market_issue")):
        reasons.append("conflicting event, sportsbook, selection or line")
    # Period-specific prices have different settlement rules. The public
    # report contract currently supports only the full event.
    if any(safe_text(row.get(k)) for k in ("period", "market_period", "provider_period", "quote_period")):
        reasons.append("period-specific market requires separate verification")
    market_keys = ("market", "bet_type", "selected_market", "type", "verified_market", "provider_market", "quote_market")
    if any(market_name(row[k]) != kind for k in market_keys if safe_text(row.get(k))):
        reasons.append("conflicting market type")
    selection = _selection_tokens(scored["selection"])
    direction = normalize_side(selection)
    if (any(number(row[k]) is None or number(row[k]) != fields["line"]
            for k in LINE_FIELDS if numeric_input_present(row.get(k))
            and not (kind == "moneyline" and safe_text(row[k]).lower() == "moneyline"))
            or re.search(r"(?<!\w)[+-]\s+\d|\d\s*[,/]\s*[+-]?\d", selection)):
        reasons.append("line must be numeric, with a decimal point if needed")
    if kind == "moneyline" and (fields["line"] is not None or HANDICAP.search(selection) or direction in {"Over", "Under"}):
        reasons.append("moneyline cannot include a handicap or total")
    if kind in PARTICIPANT_PREFIX:
        participant = selection_key(scored)
        if re.search(r"(?<![\w.+-])\d+\.\d+(?![\w.])", participant):
            reasons.append("embedded handicap must have an explicit sign")
        if (direction in {"Over", "Under"} or not participant or len(HANDICAP.findall(selection)) > 1
                or _contradicts(row, participant, "team", "selection_team")):
            reasons.append("one matching participant and at most one handicap required")
    if kind in {"total", "team_total", "player_prop"}:
        if len(re.findall(r"\b(?:over|under)\b", selection)) != 1 or re.search(r"\bo\s*/\s*u", selection):
            reasons.append("exactly one over or under side required")
    if kind == "total" and fields["team"]:
        reasons.append("team-specific selection requires a team total")
    if kind == "total" and not re.fullmatch(r"(?:(?:game )?total[ :]+)?(?:over|under)(?: \+?\d+(?:\.\d+)?)?", selection):
        reasons.append("game total requires an unqualified side and line")
    if kind in SUPPORTED_MARKETS and kind != "moneyline":
        if fields["line"] is None or not has_exact_market_line({**canonical, "market_type": kind}):
            reasons.append("exact line and side required")
        elif kind in {"team_total", "total"} and fields["line"] < 0:
            reasons.append("negative total line")
        if kind == "player_prop" and (not fields["player"] or not fields["prop_name"]
                                      or _contradicts(row, fields["prop_name"], "stat_type")):
            reasons.append("one matching player and stat required")
        if kind == "team_total":
            participant = re.sub(r"\b(?:team total|over|under)\b(?:\s*[+-]?\d+(?:\.\d+)?)?", "", selection).strip(" :")
            if (not fields["team"] or participant and participant != _selection_tokens(fields["team"])
                    or _contradicts(row, fields["team"], "selection_team")):
                reasons.append("matching team required for team total")
    return reasons


def _timing_issues(row: Mapping[str, Any], fields: dict[str, Any], observed: datetime | None,
                   start: datetime | None, now: datetime) -> list[str]:
    reasons = []
    if any(utc_time(row[key]) != start for key in START_FIELDS if safe_text(row.get(key))):
        reasons.append("conflicting event start")
    if any(utc_time(row[key]) != observed for key in PRICE_TIMES if safe_text(row.get(key))):
        reasons.append("conflicting quote timestamp")
    if not start or start <= now or _flag(row, "is_live", "live", "in_play"):
        reasons.append("future event start with timezone required")
    if not observed or not timedelta(0) <= now - observed < MAX_AGE:
        reasons.append("fresh price timestamp with timezone required")
    elif start and start > now:
        expiry = min(start, observed + MAX_AGE)
        if safe_text(row.get("expires_at_utc")):
            supplied = utc_time(row["expires_at_utc"])
            if not supplied or supplied <= now:
                reasons.append("expired quote")
            else:
                expiry = min(expiry, supplied)
        fields["expires_at_utc"] = expiry.isoformat()
    return reasons


def review_quote(row: Mapping[str, Any], scored: Mapping[str, Any], now: datetime) -> tuple[dict[str, Any], list[str]]:
    """Validate the original receipt before retaining a narrow, re-checkable set of fields."""
    from .report_verification_gate import _restriction, source_denies_value, verify_current_provider_match

    canonical = canonical_market_row(row)
    observed = utc_time(first_value(row, *PRICE_TIMES))
    start = utc_time(first_value(row, *START_FIELDS))
    manual = is_manual_verified_input(row)
    provider = first_value(row, "provider", "odds_provider", "api_provider")
    provider_id = first_value(row, "provider_event_id")
    verified = _flag(row, "provider_verified", "current_provider_verified")
    source = first_value(row, "source_mode", "report_source_mode", "odds_status").lower()
    method = first_value(row, "verification_method", "price_verification_method").lower()
    model_source = first_value(row, "model_probability_source", "probability_source", "raw_model_probability_source")
    fields = {
        "source_mode": source,
        "manual_attestation": manual,
        "verification_method": method or ("automated_provider" if verified else ""),
        "provider": provider, "provider_event_id": provider_id, "provider_verified": verified,
        "price_timestamp": observed.isoformat() if observed else "",
        "event_start_utc": start.isoformat() if start else "",
        "expires_at_utc": "",
        "model_probability_source": model_source,
        "sports_analysis_supported": _flag(row, "sports_analysis_supported"),
        "line": number(canonical.get("line")),
        "player": first_value(row, "player", "player_name"),
        "prop_name": first_value(row, "prop_name", "stat_type"),
        "team": first_value(row, "team", "selection_team"),
    }
    reasons = []
    # Row state and publish restrictions survive replay through raw CSV.
    # Optimizer-specific WATCH and WAIT instructions are preserved by its own
    # action selector, but other publication vetoes must not disappear.
    if _restriction({k: v for k, v in row.items() if k not in {
        "final_action", "source_action", "personal_action", "agent_decision", "final_decision", "final_recommendation"
    }}):
        reasons.append("source publication restricted")
    if scored.get("ev") and scored["ev"] > 0 and source_denies_value(row):
        reasons.append("source value was not positive")
    reasons.extend(_market_issues(row, scored, canonical, fields))
    reasons.extend(_timing_issues(row, fields, observed, start, now))
    modes = {safe_text(row[k]).lower().replace("-", "_").replace(" ", "_")
             for k in ("source_mode", "report_source_mode") if safe_text(row.get(k))}
    methods = {safe_text(row[k]).lower() for k in ("verification_method", "price_verification_method")
               if safe_text(row.get(k))}
    manual_ok = (manual and modes <= {"manual_verified", "manually_verified", "manual_verified_input"}
                 and methods <= {"manual", "operator", "manual_entry", "manual_verified"}
                 and not _denied(row, "manual_attestation", "operator_attestation", "price_attested"))
    provider_ok = (source == "provider" and modes <= {"provider"} and provider and provider_id and verified
                   and not _contradicts(row, provider, "odds_provider", "api_provider")
                   and not _denied(row, "provider_verified", "current_provider_verified"))
    if not manual_ok and not provider_ok:
        reasons.append("operator attestation or verified provider receipt required")
    if _denied(row, "odds_verified", "price_verified", "market_verified", "odds_value_supported", "quote_matched"):
        reasons.append("unverified price or market")
    if _flag(row, "is_demo", "demo", "demo_data", "is_demo_data", "synthetic", "synthetic_fixture",
             "is_synthetic", "is_fixture", "fallback_used", "report_accounting_quarantined"):
        reasons.append("demo, fallback or quarantined source")
    # 'outcome' doubles as the pre-event selection (for example, Draw).
    if any(_grade(row[k]) in SETTLED for k in GRADE_FIELDS if k != "outcome" and k in row):
        reasons.append("settled result cannot be a pre-event quote")
    statuses = " ".join(re.sub(r"[-_\s]+", " ", safe_text(row.get(k)).lower()) for k in (
        "event_status", "status", "game_status", "market_status", "line_status", "odds_status", "provider_match_status",
        "price_status", "api_match_status", "result_status", "market_freshness_status",
    ))
    if re.search(r"\b(?:closed|suspended|cancel\w*|in progress|in ?play|live|expired|stale|mismatch\w*|unmatched|"
                 r"not matched|no match|postponed|final|graded|settled|started|blocked|unverified|unavailable)\b", statuses):
        reasons.append("market unavailable or no exact match")

    sources = [re.sub(r"[-_\s]+", "_", safe_text(row.get(key)).lower()) for key in (
        "model_probability_source", "probability_source", "raw_model_probability_source", "calibrated_probability_source"
    )]
    if (scored["model_probability"] is None or scored["calibrated_probability"] is None
            or any(source in {"market", "price", "odds"} or any(token in source for token in (
                "fallback", "implied", "market_baseline", "price_only", "base_market", "odds_only", "consensus",
                "market_probability", "confidence", "market_only", "no_vig", "novig",
            )) for source in sources)
            or not fields["sports_analysis_supported"] or _flag(row, "ara_requires_independent_probability")
            or _denied(row, "sports_analysis_supported", "model_supported", "sports_analysis_passed")):
        reasons.append("independent sports model probability required")

    # Keep the same report-verification boundary on every path. Recomputed
    # price math takes precedence over any pre-filled edge and EV columns.
    if not reasons and scored["ev"] is not None and scored["ev"] > 0:
        candidate = {**row, **fields, **scored, "model_market_edge": scored["calibrated_edge"],
                     "expected_value_per_unit": scored["ev"], "decimal_odds": row.get("decimal_odds")}
        receipt = verify_current_provider_match(candidate, now=now)
        if not receipt["verified"]:
            reasons.extend(receipt["reasons"])
        elif receipt["verified_price"] != scored["decimal_odds"] or utc_time(receipt["verified_timestamp"]) != observed:
            reasons.append("quoted price or timestamp mismatch")
    return fields, reasons
