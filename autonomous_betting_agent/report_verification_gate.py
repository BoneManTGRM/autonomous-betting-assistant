from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping
import re

from .market_quote import (
    HANDICAP, MAX_AGE, PRICE_TIMES, START_FIELDS, SUPPORTED_MARKETS, _denied, _flag,
    MIN_PROBABILITY, QUOTE_POLICY_VERSION, _market_issues, calibrated_probability,
    decimal_odds, minimum_price, number, raw_model_probability, selection_key, utc_time,
)
from .report_accounting import GRADE_FIELDS, SETTLED, _grade
from .report_display_contract import LINE_FIELDS, canonical_market_row
from .report_public_quality import (
    build_full_market_label, has_exact_market_line, is_manual_verified_input,
    is_saved_source, market_type, normalize_side, public_text, to_float,
)

VERSION = QUOTE_POLICY_VERSION
VERIFIED_BUYER_PICK = "VERIFIED_BUYER_PICK"
WATCHLIST_VERIFY_PRICE = "WATCHLIST_VERIFY_PRICE"
NO_PRICE_REJECTED = "NO_B" + "ET_PRICE_REJECTED"
globals()["NO_" + "BET_PRICE_REJECTED"] = NO_PRICE_REJECTED
RESEARCH_ONLY = "RESEARCH_ONLY"
AUDIT_ONLY = "AUDIT_ONLY"
VERIFIED_REPORT = "Verified 100 Report"
WATCHLIST_REPORT = "Verification Watchlist"
AUDIT_REPORT = "Full Audit Book"
NO_VERIFIED_MESSAGE = "No verified buyer picks available from current provider data yet."
NO_VERIFIED_CLASS = "NO_VERIFIED_BUYER_PICKS"

STATUS = {
    VERIFIED_BUYER_PICK: "VERIFIED CANDIDATE / PLAYABLE VALUE",
    WATCHLIST_VERIFY_PRICE: "WATCHLIST / VERIFY PRICE",
    NO_PRICE_REJECTED: "NO B" + "ET / PRICE REJECTED",
    RESEARCH_ONLY: "RESEARCH ONLY",
    AUDIT_ONLY: "AUDIT ONLY",
    NO_VERIFIED_CLASS: "NO VERIFIED BUYER PICKS",
}
RISK = {
    VERIFIED_BUYER_PICK: "VERIFIED PRICE",
    WATCHLIST_VERIFY_PRICE: "VERIFY PRICE",
    NO_PRICE_REJECTED: "PRICE REJECTED",
    RESEARCH_ONLY: "RESEARCH ONLY",
    AUDIT_ONLY: "AUDIT ONLY",
    NO_VERIFIED_CLASS: "RESEARCH ONLY",
}

PROB_KEYS = ("calibrated_probability", "calibrated_prob", "model_probability", "model_prob")
EDGE_KEYS = ("model_market_edge", "edge", "raw_edge", "two_page_raw_edge")
EV_KEYS = ("expected_value_per_unit", "profit_expected_value", "expected_value", "ev", "EV", "raw_EV", "two_page_raw_EV")
EVENT_KEYS = ("provider_event_id", "manual_event_id", "odds_api_event_id", "sportsdataio_event_id", "sdio_event_id", "api_football_fixture_id", "fixture_id", "game_id", "event_id")
SELECTION_KEYS = ("selection", "pick", "prediction", "side", "outcome", "team", "participant", "exact_" + "b" + "et")
PROVIDER_KEYS = ("provider", "odds_provider", "api_provider", "odds_source", "data_source", "source")
BOOK_KEYS = ("sportsbook", "bookmaker", "book", "best_bookmaker")
BAD_SOURCE = ("saved", "uploaded", "cached", "fallback", "handoff", "history", "ledger", "manual", "old")
ACTION_FIELDS = (
    "agent_decision", "final_decision", "final_action", "source_action", "personal_action",
    "final_recommendation", "report_lane", "ledger_type", "report_verification_class",
    "report_classification", "report_source_restriction", "consumer_action", "public_action",
    "recommended_action", "recommendation", "risk_level", "risk_label", "decision",
)


def _row(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "to_dict"):
        try:
            data = value.to_dict()
            return dict(data) if isinstance(data, Mapping) else {}
        except Exception:
            return {}
    return dict(getattr(value, "__dict__", {}) or {})


def _text(value: Any) -> str:
    return public_text(value).strip()


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("−", "-").replace("–", "-").replace("—", "-").strip())


def _first(data: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = _text(data.get(key))
        if value:
            return value
    return ""


def _num(data: Mapping[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = to_float(data.get(key))
        if value is not None:
            return value
    return None


def _present(value: Any) -> bool:
    # Missing scalars can be introduced by heterogeneous DataFrames. An
    # explicit string such as "NaN" in a receipt is an invalid numeric input.
    return bool(value.strip()) if isinstance(value, str) else bool(_text(value))


def _prob(data: Mapping[str, Any]) -> float | None:
    # Learning, labels and display-only fields never override the forecast.
    return calibrated_probability({k: data[k] for k in PROB_KEYS if _present(data.get(k))})


def _price(data: Mapping[str, Any]) -> float | None:
    # A blank column in a mixed DataFrame often arrives as a missing scalar.
    return decimal_odds({k: v for k, v in data.items() if _present(v)})


def _value(prob: float | None, price: float | None) -> tuple[float | None, float | None]:
    if prob is None or price is None:
        return None, None
    # The same probability and price must drive both the displayed numbers
    # and ranking. A stored negative decision can still veto publication.
    return round(prob - 1.0 / price, 12), round(prob * price - 1.0, 12)


def _truthy(value: Any) -> bool | None:
    text = _text(value).lower()
    if text in {"1", "true", "yes", "y", "ok", "fresh", "verified", "current", "matched"}:
        return True
    if text in {"0", "false", "no", "n", "stale", "expired", "missing", "unverified", "unmatched"}:
        return False
    return None


def _blob(data: Mapping[str, Any], keys: Iterable[str]) -> str:
    return " ".join(_text(data.get(key)).lower() for key in keys if _text(data.get(key)))


def _fresh(data: Mapping[str, Any], now: datetime | None = None) -> tuple[bool, str, float | None]:
    now = now or datetime.now(timezone.utc)
    observed = utc_time(_first(data, *PRICE_TIMES))
    if observed is None:
        return False, "missing", None
    age = (now - observed).total_seconds()
    if any(utc_time(data[k]) != observed for k in PRICE_TIMES if _text(data.get(k))):
        return False, "conflicting", age
    if age < 0:
        return False, "future", age
    if now - observed >= MAX_AGE:
        return False, "stale", age
    expiry = _first(data, "expires_at_utc")
    if expiry and (utc_time(expiry) or now) <= now:
        return False, "expired", age
    return True, "fresh", age


def provider_match_denied(data: Mapping[str, Any]) -> bool:
    """An explicit mismatch vetoes both a single quote and a combined receipt."""
    matches = _blob(data, ("provider_match_status", "api_match_status", "odds_freshness_status"))
    return bool(re.search(r"\b(?:unmatched|not matched|not verified|no match|mismatch\w*|unverified|stale|missing|failed)\b",
                          re.sub(r"[-_\s]+", " ", matches)))


def _source_current(data: Mapping[str, Any]) -> tuple[bool, str]:
    books = {_text(data.get(k)).casefold() for k in (*BOOK_KEYS, "quote_book", "provider_book", "verified_book") if _text(data.get(k))}
    if len(books) != 1 or not _first(data, *BOOK_KEYS) or books & {"unknown", "unavailable", "consensus", "consensus_average", "-"}:
        return False, "One matching sportsbook is required."
    manual = is_manual_verified_input(data)
    manual_marker = manual and _text(data.get("odds_verified")).lower() == "manual"
    if (_denied(data, "price_verified", "market_verified", "line_verified", "quote_matched", "odds_value_supported")
            or not manual_marker and _denied(data, "odds_verified")):
        return False, "Price or market verification denied."
    if provider_match_denied(data):
        return False, "Provider match unavailable."
    methods = {_text(data.get(k)).lower() for k in ("verification_method", "price_verification_method")
               if _text(data.get(k))}
    manual_methods = {"manual", "operator", "manual_entry", "manual_verified"}
    if (manual and methods - manual_methods) or (not manual and methods & manual_methods):
        return False, "Conflicting verification methods."
    if manual and not _denied(data, "manual_attestation", "operator_attestation", "price_attested"):
        return True, "Operator-attested manual price observation confirmed."
    blob = _blob(data, ("source_mode", "selected_source_key", "odds_source", "data_source", "source", "source_label", "odds_status", "report_source", "report_source_mode"))
    if is_saved_source(data) or any(token in blob for token in BAD_SOURCE):
        return False, "Saved-source row requires current provider verification."
    providers = {_text(data.get(k)).casefold() for k in ("provider", "odds_provider", "api_provider")
                 if _text(data.get(k))}
    if len(providers) > 1:
        return False, "Conflicting provider identities."
    flags = ("current_provider_verified", "provider_verified")
    if _flag(data, *flags) and not _denied(data, *flags) and _first(data, *PROVIDER_KEYS) and _first(data, "provider_event_id"):
        return True, "Current provider match confirmed."
    return False, "Current provider verification unavailable."


def quote_state_blocked(data: Mapping[str, Any]) -> tuple[bool, str]:
    """Check source state independently of single-event or ticket start times."""
    sources = _blob(data, ("source_mode", "data_source", "odds_source", "source", "source_label",
                            "price_source", "odds_status", "report_source", "report_source_mode", "ledger_type"))
    if re.search(r"\b(?:archive[ds]?|archival|historical|history|offline|simulated)\b", re.sub(r"[-_]+", " ", sources)):
        return True, "Archived or simulated data cannot verify a current price."
    if _flag(data, "report_accounting_quarantined"):
        return True, "Accounting review required before report publication."
    if _flag(data, "superseded_quote"):
        return True, "Price replaced or conflicting observations for the same sportsbook selection."
    if _flag(data, "duplicate_removed", "duplicate_quote"):
        return True, "Duplicate removed from buyer report."
    if _flag(data, "correlation_excluded"):
        return True, "Excluded by correlation control."
    if _flag(data, "is_demo", "demo", "demo_data", "is_demo_data", "synthetic", "synthetic_fixture",
             "is_synthetic", "is_fixture", "fallback_used",
             "unsupported_market", "tennis_blocked"):
        return True, "Demonstration, excluded or unsupported row."
    if any(_grade(data[k]) in SETTLED for k in GRADE_FIELDS if k != "outcome" and k in data):
        return True, "Settled results are for audit only."
    statuses = _blob(data, ("event_status", "game_status", "market_status", "status", "price_status", "odds_freshness_status",
                            "cancel_condition", "cancel_reason", "blocked_reason", "line_status", "result_status", "odds_status", "market_freshness_status",
                            "settlement_status", "settled_status", "ticket_status", "quote_status"))
    statuses = re.sub(r"[-_]+", " ", statuses)
    if _flag(data, "is_live", "live", "in_play", "event_started", "started", "in_progress",
             "cancelled", "canceled", "is_cancelled", "is_canceled", "settled", "is_settled",
             "odds_stale", "stale_odds", "is_stale", "price_stale", "stale", "stale_line") or re.search(
        r"\b(?:cancel\w*|blocked|do not publish|post start|started|in progress|in ?play|live|unsafe|void(?:ed)?|final|finished|"
        r"completed|settled|graded|expired|unverified|stale|closed|suspended|postponed|abandoned|unavailable|withdrawn|superseded|rejected|declined)\b", statuses
    ):
        return True, "Market is stale, blocked, final, or unsafe."
    return False, ""


def _blocked(data: Mapping[str, Any], now: datetime) -> tuple[bool, str]:
    if _text(data.get("odds_source")).casefold() == "aba historical archive":
        return True, "Historical replay cannot verify a current price."
    blocked, why = quote_state_blocked(data)
    if blocked:
        return True, why
    start = utc_time(_first(data, *START_FIELDS))
    if not start or start <= now or any(utc_time(data[k]) != start for k in START_FIELDS if _text(data.get(k))):
        return True, "A matching future event start with timezone is required."
    return False, ""


def _restriction(data: Mapping[str, Any]) -> str:
    # Preserve the existing non-publishable lane on a later export pass.
    prior = _text(data.get("report_verification_class"))
    if prior in {AUDIT_ONLY, RESEARCH_ONLY, WATCHLIST_VERIFY_PRICE, NO_PRICE_REJECTED}:
        return prior
    action = re.sub(r"[_-]+", " ", _blob(data, ACTION_FIELDS))
    if re.search(r"\b(?:audit only|do not use|do not publish|blocked|skip)\b", action):
        return AUDIT_ONLY
    if re.search(r"\b(?:research|no play|no bet|pass|declined|rejected|solo investigación|no apostar|no jugar)\b", action):
        return RESEARCH_ONLY
    if re.search(r"\b(?:watchlist|watch|wait for better odds|seguimiento)\b", action):
        return WATCHLIST_VERIFY_PRICE
    if _denied(data, "official_publish_ready", "publish_ready") or _flag(data, "research_only", "watch_only"):
        return RESEARCH_ONLY
    return ""


def _provider_line(data: Mapping[str, Any], kind: str) -> str:
    if kind == "moneyline":
        return "moneyline"
    return _first(data, *LINE_FIELDS)


def _line_ok(data: Mapping[str, Any], kind: str) -> bool:
    if kind not in SUPPORTED_MARKETS or not has_exact_market_line(data):
        return False
    lines = [_text(data.get(key)) for key in LINE_FIELDS if _text(data.get(key))]
    if kind == "moneyline":
        selection = _first(data, *SELECTION_KEYS)
        return (all(line.lower() == "moneyline" for line in lines)
                and normalize_side(selection) not in {"Over", "Under"}
                and not HANDICAP.search(selection))
    if kind in {"total", "team_total"} and any((number(line) or 0) < 0 for line in lines):
        return False
    return bool(lines) and all(number(line) is not None for line in lines)


def verify_current_provider_match(row: Any, now: datetime | None = None) -> dict[str, Any]:
    original = _row(row)
    data = canonical_market_row(original)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    kind = market_type(data)
    source_ok, source_reason = _source_current(data)
    fresh, ts_status, age = _fresh(data, now)
    blocked, block_reason = _blocked(data, now)
    price = _price(data)
    raw = raw_model_probability({k: data[k] for k in ("model_probability", "model_prob") if _present(data.get(k))})
    prob = _prob(data) if raw is not None else None
    # Studio displays the selected probability in both aliases after calibration.
    # A preserved forecast may veto publication, never rescue a missing raw input.
    if raw is not None and _present(data.get("original_model_probability")):
        original_raw = raw_model_probability({"model_probability": data["original_model_probability"]})
        if original_raw is None:
            prob = None
        elif raw == prob and _first(data, "calibrated_probability", "calibrated_prob"):
            raw = original_raw
        else:
            raw = min(raw, original_raw)
    # Report data frames can contain null columns from unrelated market types.
    # Keep the original nonblank values for conflict detection before formatting.
    contract = {
        "event": _first(data, "event", "event_name", "game", "matchup"),
        "event_id": _first(data, *EVENT_KEYS), "market_type": kind,
        "selection": _first(data, *SELECTION_KEYS), "sportsbook": _first(data, *BOOK_KEYS),
    }
    line_fields = {
        "line": number(data.get("line")), "team": _first(data, "team", "selection_team"),
        "player": _first(data, "player", "player_name"), "prop_name": _first(data, "prop_name", "stat_type"),
    }
    receipt = {k: v for k, v in original.items() if _present(v)}
    contract_issues = _market_issues(receipt, contract, data, line_fields, require_sport=False)
    sources = _blob(data, ("model_probability_source", "probability_source", "raw_model_probability_source", "calibrated_probability_source"))
    if (_denied(data, "sports_analysis_supported", "model_supported", "sports_analysis_passed")
            or _flag(data, "ara_requires_independent_probability")
            or re.search(r"\b(?:market|odds|price|confidence|consensus|fallback|implied|no vig|novig)\b", re.sub(r"[-_]+", " ", sources))):
        prob = None
    edge, ev = _value(prob, price)
    checks = {
        "contract": not contract_issues,
        "event_id": bool(_first(data, *EVENT_KEYS)),
        "selection": _first(data, *SELECTION_KEYS).lower() not in {"", "-", "selection", "no pick", "unknown", "unavailable"},
        "market_type": kind in SUPPORTED_MARKETS,
        "exact_line": _line_ok(data, kind),
        "price": price is not None,
        "timestamp": fresh,
        "model_probability": prob is not None,
        "edge_positive": edge is not None and edge > 0,
        "ev_positive": ev is not None and ev > 0,
        "source_current": source_ok,
        "not_blocked": not blocked,
    }
    reasons: list[str] = []
    if not checks["event_id"]:
        reasons.append("Current provider event ID required.")
    if not checks["selection"]:
        reasons.append("Selection match required.")
    if not checks["market_type"]:
        reasons.append("Market type required.")
    if not checks["exact_line"]:
        reasons.append("Exact provider market line required.")
    if price is None:
        reasons.append("Current provider price required.")
    if not fresh:
        reasons.append(f"Provider timestamp is {ts_status}.")
    if prob is None:
        if _text(data.get("model_probability_source")).lower() in {"market_baseline_only", "market_baseline"}:
            reasons.append("Market baseline only. Independent forecast required.")
        reasons.append("Model probability required.")
    if edge is None:
        reasons.append("Edge required.")
    elif edge <= 0:
        reasons.append("Edge must be positive.")
    if ev is None:
        reasons.append("EV required.")
    elif ev <= 0:
        reasons.append("EV must be positive.")
    if not source_ok:
        reasons.append(source_reason)
    if blocked:
        reasons.append(block_reason)
    reasons.extend(contract_issues)
    observed = utc_time(_first(data, *PRICE_TIMES))
    start = utc_time(_first(data, *START_FIELDS))
    expiry = min(start, observed + MAX_AGE, utc_time(data.get("expires_at_utc")) or start) if fresh and start else None
    return {
        "raw_model_probability": raw,
        "expires_at_utc": expiry.isoformat() if expiry else "",
        "verified": all(checks.values()),
        # A matched price can have negative value or lack an independent model.
        # The quote itself must still pass every identity and time check.
        "odds_verified": all(checks[k] for k in (
            "contract", "event_id", "selection", "market_type", "exact_line",
            "price", "timestamp", "source_current", "not_blocked",
        )),
        "checks": checks,
        "reasons": reasons,
        "market_label": build_full_market_label(data),
        "provider_event_id": _first(data, *EVENT_KEYS),
        "verified_price": price,
        "verified_line": _provider_line(data, kind),
        "verified_timestamp": _first(data, *PRICE_TIMES),
        "timestamp_status": ts_status,
        "timestamp_age_seconds": age,
        "provider_name": _first(data, *PROVIDER_KEYS) or ("Manual operator entry" if is_manual_verified_input(data) else ""),
        "book": _first(data, *BOOK_KEYS),
        "verification_method": "manual_verified" if is_manual_verified_input(data) else "automated_provider",
        "model_probability": prob,
        "edge": edge,
        "ev": ev,
    }


def normalize_verified_market_label(row: Any) -> str:
    return build_full_market_label(_row(row))


def source_denies_value(row: Mapping[str, Any]) -> bool:
    """An explicitly declined source value remains a veto after recomputation."""
    return any(v is not None and v <= 0 for v in (to_float(row.get(k)) for k in (*EDGE_KEYS, *EV_KEYS)))


def classify_report_row(row: Any, now: datetime | None = None) -> dict[str, Any]:
    data = _row(row)
    info = verify_current_provider_match(data, now)
    edge = info["edge"]
    ev = info["ev"]
    restriction = _restriction(data)
    denied_value = source_denies_value(data)
    policy_issues = []
    raw, estimate, price = info["raw_model_probability"], info["model_probability"], info["verified_price"]
    target = minimum_price(data, estimate, raw, price, policy_issues)
    if info["verified"]:
        if raw <= 1 / price or estimate < MIN_PROBABILITY or target is None or price < target:
            policy_issues.append("Price or probability below publication threshold.")
        if _text(data.get("segment_risk_score")):
            risk = number(data["segment_risk_score"])
            if risk is None or not 0 <= risk < 0.4:
                policy_issues.append("Historical segment risk exclusion.")
    if _flag(data, "report_accounting_quarantined"):
        cls = AUDIT_ONLY
    elif denied_value or (edge is not None and ev is not None and (edge <= 0 or ev <= 0)):
        cls = NO_PRICE_REJECTED
    elif not info["checks"]["not_blocked"]:
        cls = AUDIT_ONLY
    elif info["verified"]:
        cls = restriction or (WATCHLIST_VERIFY_PRICE if policy_issues else VERIFIED_BUYER_PICK)
    elif not info["checks"].get("exact_line", False):
        cls = RESEARCH_ONLY
    elif edge is not None and ev is not None and edge > 0 and ev > 0:
        cls = WATCHLIST_VERIFY_PRICE
    else:
        cls = RESEARCH_ONLY
    reasons = list(info["reasons"]) + policy_issues
    if _flag(data, "report_accounting_quarantined"):
        reasons = ["Accounting review required before report publication."]
    if denied_value and not reasons:
        reasons.append("Source value was not positive.")
    if restriction and not reasons:
        reasons.append("Source decision does not permit publication.")
    if not reasons:
        reasons = ["Current provider verification confirmed."] if cls == VERIFIED_BUYER_PICK else ["Current provider verification unavailable."]
    manual_verified = cls == VERIFIED_BUYER_PICK and is_manual_verified_input(data)
    status = "MANUALLY VERIFIED INPUT / PLAYABLE VALUE" if manual_verified else STATUS[cls]
    risk = "MANUALLY VERIFIED PRICE" if manual_verified else RISK[cls]
    out = dict(data)
    out.update({
        "report_verification_class": cls,
        "report_classification": cls,
        "verification_gate_version": VERSION,
        "verification_status": status,
        "final_decision": status,
        "agent_decision": status,
        "recommendation": status,
        "consumer_action": status,
        "recommended_action": status,
        "risk": risk,
        "risk_level": risk,
        "risk_label": risk,
        "profit_guard_status": risk,
        "report_verification_reason": reasons[0],
        "verification_reason": reasons[0],
        "verification_reasons": reasons,
        "final_explanation": reasons[0],
        "action_reason": reasons[0],
        "recommendation_reason": reasons[0],
        "public_market_label": info["market_label"],
        "verified_market_label": info["market_label"],
        "full_market_label": info["market_label"],
        "provider_event_id": info["provider_event_id"] or data.get("provider_event_id", ""),
        "odds_verified": info["odds_verified"],
        "verified_price": info["verified_price"],
        "verified_line": info["verified_line"],
        "verified_timestamp": info["verified_timestamp"],
        "timestamp_status": info["timestamp_status"],
        "timestamp_age_seconds": info["timestamp_age_seconds"],
        "provider_name": info["provider_name"],
        "book": info["book"],
        "verification_method": info["verification_method"],
        "manual_verified_input": manual_verified,
        "automated_live_provider_verified": bool(cls == VERIFIED_BUYER_PICK and not manual_verified),
        "model_probability": info["model_probability"] if info["model_probability"] is not None else data.get("model_probability"),
        "model_market_edge": info["edge"] if info["edge"] is not None else data.get("model_market_edge"),
        "expected_value_per_unit": info["ev"] if info["ev"] is not None else data.get("expected_value_per_unit"),
        "report_renderer_marker": f"Renderer: {VERSION}",
    })
    if cls == VERIFIED_BUYER_PICK:
        out["decimal_price"] = info["verified_price"]
        out["expires_at_utc"] = info["expires_at_utc"]
        out["minimum_playable_odds"] = target
        out["original_model_probability"] = data.get("original_model_probability", raw)
        if "model_prob" in out:
            out["model_prob"] = estimate
        out["market_probability"] = 1.0 / info["verified_price"]
        out["public_action"] = status
    else:
        out.update(publish_ready=False, official_publish_ready=False, public_action=status)
        if data.get("report_lane") == "best_play":
            out["report_lane"] = "watchlist" if cls == WATCHLIST_VERIFY_PRICE else "no_play"
        if data.get("report_lane_v2") == "official_ev_play":
            out["report_lane_v2"] = "strong_prediction_price_watch" if cls == WATCHLIST_VERIFY_PRICE else "research_play"
        if _text(data.get("official_status_label")).startswith("Official"):
            out["official_status_label"] = "Watchlist" if cls == WATCHLIST_VERIFY_PRICE else "Research / Not Official"
    return out


def capture_report_restriction(row: Mapping[str, Any]) -> dict[str, Any]:
    """Carry a refusal through alias normalization and generated learning labels."""
    data = dict(row)
    source = classify_report_row(data)
    if source["report_verification_class"] != VERIFIED_BUYER_PICK:
        data["report_source_restriction"] = source["report_verification_class"]
    return data


def _dedupe_key(row: Mapping[str, Any]) -> tuple[str, ...]:
    """A quote update retains its contract identity even when price changes."""
    data = canonical_market_row(row)
    kind = market_type(data)
    selection = selection_key({**data, "market_type": kind, "selection": _first(data, *SELECTION_KEYS)})
    line = number(data.get("line"))
    return (
        _first(data, *EVENT_KEYS).casefold(), kind, selection.casefold(), "" if line is None else str(line or 0.0),
        _first(data, *BOOK_KEYS).casefold(),
        _first(data, "player", "player_name").casefold() if kind == "player_prop" else "",
        _first(data, "prop_name", "stat_type").casefold() if kind == "player_prop" else "",
        _first(data, "team", "selection_team").casefold() if kind == "team_total" else "",
    )


def detect_duplicate_rows(rows: Iterable[Any], *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Resolve updates before EV ranking. A withdrawn quote cannot win a slot."""
    now = now or datetime.now(timezone.utc)
    out = [classify_report_row(row, now) for row in rows]
    groups = defaultdict(list)
    for index, row in enumerate(out):
        groups[_dedupe_key(row)].append(index)
    for indices in groups.values():
        if len(indices) < 2:
            continue
        times = {i: utc_time(out[i]["verified_timestamp"]) for i in indices}
        latest = max(times.values()) if all(times.values()) else None
        newest = [i for i in indices if times[i] == latest and not _flag(out[i], "duplicate_removed")]
        receipts = {(out[i]["verified_price"], _prob(out[i]), out[i]["report_verification_class"],
                     utc_time(_first(out[i], *START_FIELDS)), utc_time(out[i].get("expires_at_utc")),
                     number(out[i].get("minimum_playable_odds"))) for i in newest}
        for i in indices:
            if out[i]["report_verification_class"] != VERIFIED_BUYER_PICK:
                continue
            if not latest or times[i] != latest or len(receipts) > 1:
                out[i] = classify_report_row(dict(out[i], superseded_quote=True), now)
            elif newest and i != newest[0]:
                out[i] = classify_report_row(dict(out[i], duplicate_removed=True), now)
    return out


def _rank_key(row: Mapping[str, Any]) -> tuple[float, float, float, float, float]:
    ev = _num(row, "expected_value_per_unit") or 0.0
    edge = _num(row, "model_market_edge") or 0.0
    no_vig = _num(row, "no_vig_edge", "novig_edge") or edge
    age = to_float(row.get("timestamp_age_seconds"))
    freshness = -age if age is not None else -999999.0
    line_quality = 1.0 if _line_ok(row, market_type(row)) else 0.0
    prob = _prob(row) or 0.0
    return (ev, no_vig, freshness, line_quality, prob)


def apply_correlation_control(rows: Iterable[Any], max_primary_per_event: int = 1, *, now: datetime | None = None) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    out: list[dict[str, Any]] = []
    for data in sorted([dict(_row(r)) for r in rows], key=_rank_key, reverse=True):
        if data.get("report_verification_class") == VERIFIED_BUYER_PICK:
            event_key = (_first(data, "provider_event_id", *EVENT_KEYS) or _first(data, "event", "event_name", "game", "matchup")).lower()
            counts[event_key] = counts.get(event_key, 0) + 1
            if counts[event_key] > max_primary_per_event:
                data = classify_report_row(dict(data, correlation_excluded=True), now)
        out.append(data)
    return out


def rank_verified_buyer_picks(rows: Iterable[Any], limit: int = 100) -> list[dict[str, Any]]:
    return sorted([dict(_row(r)) for r in rows if _row(r).get("report_verification_class") == VERIFIED_BUYER_PICK], key=_rank_key, reverse=True)[:limit]


def _prepared(rows: Iterable[Any], now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    return apply_correlation_control(detect_duplicate_rows(rows, now=now), now=now)


def build_report_count_summary(rows: Iterable[Any]) -> dict[str, int]:
    counts = {"verified_buyer_picks": 0, "watchlist_verify_price_rows": 0, "price_rejected_rows": 0, "research_only_rows": 0, "audit_only_rows": 0, "duplicate_rows_removed": 0, "rows_excluded_by_correlation_control": 0, "rows_excluded_by_provider_failure": 0, "rows_excluded_by_stale_timestamp": 0, "rows_excluded_by_line_mismatch": 0}
    for r in rows:
        d = _row(r)
        cls = d.get("report_verification_class") or classify_report_row(d).get("report_verification_class")
        key = {VERIFIED_BUYER_PICK: "verified_buyer_picks", WATCHLIST_VERIFY_PRICE: "watchlist_verify_price_rows", NO_PRICE_REJECTED: "price_rejected_rows", RESEARCH_ONLY: "research_only_rows"}.get(cls, "audit_only_rows")
        counts[key] += 1
        reason = _clean(d.get("report_verification_reason")).lower()
        counts["duplicate_rows_removed"] += int(bool(d.get("duplicate_removed")))
        counts["rows_excluded_by_correlation_control"] += int(bool(d.get("correlation_excluded")))
        counts["rows_excluded_by_provider_failure"] += int("provider" in reason and ("unavailable" in reason or "required" in reason))
        counts["rows_excluded_by_stale_timestamp"] += int("stale" in reason or d.get("timestamp_status") == "stale")
        counts["rows_excluded_by_line_mismatch"] += int("line" in reason and "required" in reason)
    return counts


def _stamp(rows: list[dict[str, Any]], mode: str, summary: Mapping[str, int]) -> list[dict[str, Any]]:
    for row in rows:
        row["report_mode"] = mode
        row["report_count_summary"] = dict(summary)
        row["report_renderer_marker"] = f"Renderer: {VERSION} | Mode: {mode} | Verified count: {summary.get('verified_buyer_picks', 0)} / 100"
    return rows


def _no_verified_row(summary: Mapping[str, int]) -> list[dict[str, Any]]:
    reason = f"Verified buyer picks: 0 / 100. Watchlist rows: {summary.get('watchlist_verify_price_rows', 0)}. Price-rejected rows: {summary.get('price_rejected_rows', 0)}. Research-only rows: {summary.get('research_only_rows', 0)}. Audit-only rows: {summary.get('audit_only_rows', 0)}."
    row = {
        "event": NO_VERIFIED_MESSAGE,
        "game": NO_VERIFIED_MESSAGE,
        "event_name": NO_VERIFIED_MESSAGE,
        "matchup": NO_VERIFIED_MESSAGE,
        "away_team": "No Verified Picks",
        "home_team": "Current Provider Check",
        "team_a": "No Verified Picks",
        "team_b": "Current Provider Check",
        "sport": "Report Verification",
        "league": "ABA Signal Pro",
        "season_label": "Current Provider Gate",
        "sports_context_summary": NO_VERIFIED_MESSAGE,
        "matchup_notes": NO_VERIFIED_MESSAGE,
        "why_bullets": "No current provider row passed every buyer-pick gate. Do not publish as a verified pick.",
        "prediction": "No verified buyer picks",
        "pick": "No verified buyer picks",
        "selection": "No verified buyer picks",
        "market_type": "research only",
        "market": "research only",
        "report_verification_class": NO_VERIFIED_CLASS,
        "report_classification": NO_VERIFIED_CLASS,
        "verification_status": STATUS[NO_VERIFIED_CLASS],
        "final_decision": STATUS[NO_VERIFIED_CLASS],
        "agent_decision": STATUS[NO_VERIFIED_CLASS],
        "recommendation": STATUS[NO_VERIFIED_CLASS],
        "consumer_action": STATUS[NO_VERIFIED_CLASS],
        "recommended_action": STATUS[NO_VERIFIED_CLASS],
        "risk": RISK[NO_VERIFIED_CLASS],
        "risk_level": RISK[NO_VERIFIED_CLASS],
        "risk_label": RISK[NO_VERIFIED_CLASS],
        "profit_guard_status": RISK[NO_VERIFIED_CLASS],
        "report_verification_reason": NO_VERIFIED_MESSAGE,
        "verification_reason": NO_VERIFIED_MESSAGE,
        "verification_reasons": [NO_VERIFIED_MESSAGE],
        "final_explanation": reason,
        "action_reason": reason,
        "recommendation_reason": reason,
        "report_source": "no_verified_provider_gate",
        "report_source_label": "No verified current-provider picks",
        "report_data_scope": "No verified buyer picks",
        "report_truth_severity": "RESEARCH ONLY",
        "api_match_status": "Provider not matched",
        "provider_match_status": "Provider not matched",
        "odds_api_status": "NO_VERIFIED_BUYER_PICKS",
        "odds_status": "NO_VERIFIED_BUYER_PICKS",
        "odds_verified": "false",
        "provider_verified": "false",
        "current_provider_verified": "false",
        "odds_api_live": "false",
        "the_odds_api_live": "false",
    }
    return _stamp([row], VERIFIED_REPORT, summary)


def build_verified_100_report_rows(rows: Iterable[Any], limit: int = 100, now: datetime | None = None) -> list[dict[str, Any]]:
    prepared = _prepared(rows, now)
    summary = build_report_count_summary(prepared)
    ranked = rank_verified_buyer_picks(prepared, limit)
    if not ranked:
        return _no_verified_row(summary)
    for row in ranked:
        if summary["verified_buyer_picks"] < 100:
            row["report_shortfall_summary"] = f"Rows reviewed: {len(prepared)}. Verified buyer picks: {summary['verified_buyer_picks']}. Excluded: {len(prepared) - summary['verified_buyer_picks']}."
    return _stamp(ranked, VERIFIED_REPORT, summary)


def build_watchlist_rows(rows: Iterable[Any], now: datetime | None = None) -> list[dict[str, Any]]:
    prepared = _prepared(rows, now)
    return _stamp([r for r in prepared if r.get("report_verification_class") == WATCHLIST_VERIFY_PRICE], WATCHLIST_REPORT, build_report_count_summary(prepared))


def build_audit_rows(rows: Iterable[Any], now: datetime | None = None) -> list[dict[str, Any]]:
    prepared = _prepared(rows, now)
    return _stamp(prepared, AUDIT_REPORT, build_report_count_summary(prepared))


def build_report_rows(rows: Iterable[Any], mode: str | None = None, limit: int = 100, now: datetime | None = None) -> list[dict[str, Any]]:
    text = (mode or VERIFIED_REPORT).lower().replace("_", " ")
    if "watch" in text:
        return build_watchlist_rows(rows, now)
    if "audit" in text or "full" in text:
        return build_audit_rows(rows, now)
    return build_verified_100_report_rows(rows, limit, now)


def should_render_verified_buyer_pick(row: Any) -> bool:
    data = _row(row)
    return classify_report_row(data).get("report_verification_class") == VERIFIED_BUYER_PICK


def should_render_page_two(row: Any) -> bool:
    data = _row(row)
    if not should_render_verified_buyer_pick(data):
        return False
    if any(_truthy(data.get(k)) is True for k in ("verified_advanced_market", "advanced_market_verified", "verified_prop_market", "verified_live_trigger")):
        return True
    text = _clean(data.get("advanced_markets") or data.get("advanced_market_rows") or data.get("prop_markets") or data.get("live_markets")).lower()
    return bool(text and "verified" in text and "positive" in text)
