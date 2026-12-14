"""Common pre-event quote checks for optimizer, subscriber previews and exports."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any, Mapping

from .report_accounting import GRADE_FIELDS, SETTLED, _grade
from .report_display_contract import LINE_FIELDS, _selection_tokens, canonical_market_row
from .report_public_quality import first_value, has_exact_market_line, is_manual_verified_input, normalize_side
from .report_verification_gate import verify_current_provider_match
from .row_normalizer import safe_text

MAX_AGE = timedelta(minutes=15)
START_FIELDS = ("event_start_utc", "commence_time", "start_time", "scheduled_start")
PRICE_TIMES = ("price_timestamp", "provider_timestamp", "odds_timestamp", "verified_timestamp")
HANDICAP = re.compile(r"(?<![\w.])[+-]\d+(?:\.\d+)?(?![\w.])")
PARTICIPANT_PREFIX = {
    "moneyline": re.compile(r"^(?:money ?line|ml)\b[ :]*"),
    "spread": re.compile(r"^(?:point spread|spread|handicap)\b[ :]*"),
    "run_line": re.compile(r"^(?:run ?line|puck line)\b[ :]*"),
}
SUPPORTED_MARKETS = {"moneyline", "spread", "run_line", "total", "team_total", "player_prop"}
MARKET_ALIASES = {
    "h2h": "moneyline", "ml": "moneyline", "ganador": "moneyline", "money_line": "moneyline",
    "handicap": "spread", "point_spread": "spread", "totals": "total", "over_under": "total",
    "prop": "player_prop", "props": "player_prop", "puck_line": "run_line",
}
QUOTE_FIELDS = (
    "source_mode", "manual_attestation", "verification_method", "provider", "provider_event_id",
    "provider_verified", "price_timestamp", "event_start_utc", "expires_at_utc", "model_probability_source",
    "line", "player", "prop_name", "team", "sports_analysis_supported",
)
TRUE = {"true", "1", "yes", "y", "verified", "confirmed", "attested", "matched", "pass"}


def number(value: Any) -> float | None:
    try:
        parsed = float(safe_text(value))
    except (ValueError, OverflowError):
        return None
    return parsed if isfinite(parsed) else None


def numeric_input_present(value: Any) -> bool:
    """Keep explicitly invalid numeric cells such as NaN distinct from blanks."""
    return value is not None and bool(str(value).strip())


def probability(value: Any) -> float | None:
    """Use fractions or explicitly marked percentages, never confidence labels."""
    text = safe_text(value)
    parsed = number(text.removesuffix("%"))
    if parsed is not None and text.endswith("%"):
        parsed /= 100.0
    return parsed if parsed is not None and 0 < parsed < 1 else None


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
        return HANDICAP.sub("", participant).strip()
    return selection


def _market_issues(row: Mapping[str, Any], scored: Mapping[str, Any],
                   canonical: Mapping[str, Any], fields: Mapping[str, Any]) -> list[str]:
    reasons = []
    kind, book, event_id = scored["market_type"], scored["sportsbook"], scored["event_id"]
    if any(safe_text(scored[k]).lower() in {"", "unknown", "-", "no pick", "unavailable"}
           for k in ("sport", "event", "event_id", "selection", "sportsbook")):
        reasons.append("event, explicit event ID, sport, selection and sportsbook required")
    if (_contradicts(row, event_id, "manual_event_id", "verified_event_id", "matched_event_id", "quote_event_id", "provider_event_id")
            or _contradicts(row, book, "bookmaker", "book", "verified_book", "provider_book", "quote_book")
            or _contradicts(row, scored["selection"], "verified_selection", "provider_selection", "quote_selection")
            or canonical.get("report_market_issue")):
        reasons.append("conflicting event, sportsbook, selection or line")
    if any(market_name(row[k]) != kind for k in ("verified_market", "provider_market", "quote_market") if safe_text(row.get(k))):
        reasons.append("conflicting market type")
    selection = _selection_tokens(scored["selection"])
    direction = normalize_side(selection)
    if (any(number(row[k]) is None for k in LINE_FIELDS if numeric_input_present(row.get(k)))
            or re.search(r"(?<!\w)[+-]\s+\d|\d\s*[,/]\s*[+-]?\d", selection)):
        reasons.append("line must be numeric, with a decimal point if needed")
    if kind == "moneyline" and (fields["line"] is not None or HANDICAP.search(selection) or direction in {"Over", "Under"}):
        reasons.append("moneyline cannot include a handicap or total")
    if kind in PARTICIPANT_PREFIX:
        participant = selection_key(scored)
        if (direction in {"Over", "Under"} or not participant or len(HANDICAP.findall(selection)) > 1
                or _contradicts(row, participant, "team", "selection_team")):
            reasons.append("one matching participant and at most one handicap required")
    if kind in {"total", "team_total", "player_prop"}:
        if len(re.findall(r"\b(?:over|under)\b", selection)) != 1 or re.search(r"\bo\s*/\s*u", selection):
            reasons.append("exactly one over or under side required")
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
    canonical = canonical_market_row(row)
    observed = utc_time(first_value(row, *PRICE_TIMES, "captured_at_utc"))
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
    reasons.extend(_market_issues(row, scored, canonical, fields))
    reasons.extend(_timing_issues(row, fields, observed, start, now))
    manual_ok = manual and not _denied(row, "manual_attestation", "operator_attestation", "price_attested")
    provider_ok = (source == "provider" and provider and provider_id and verified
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
                     "expected_value_per_unit": scored["ev"]}
        receipt = verify_current_provider_match(candidate, now=now)
        if not receipt["verified"]:
            reasons.extend(receipt["reasons"])
        elif receipt["verified_price"] != scored["decimal_odds"] or utc_time(receipt["verified_timestamp"]) != observed:
            reasons.append("quoted price or timestamp mismatch")
    return fields, reasons
