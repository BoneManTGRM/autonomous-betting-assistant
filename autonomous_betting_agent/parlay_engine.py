"""Single, versioned pre-event decision boundary for simultaneous tickets.

An unquoted product of prices is only a research scenario. Joint evidence must
be supplied by a trusted model adapter, never inferred from a leg's labels.
The adapter provides a ticket-bound probability and out-of-sample lower bound,
method, version, validation reference and original model observation time.
"""
from __future__ import annotations

import hashlib
import heapq
import itertools
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from .market_quote import (
    MAX_AGE, PRICE_TIMES, START_FIELDS, TRUE, _contradicts, _denied, decimal_odds, market_name, number,
    probability, selection_key as quote_selection, utc_time, calibrated_probability,
)
from .report_display_contract import canonical_market_row
from .report_public_quality import first_value, market_type
from .report_verification_gate import _restriction, provider_match_denied, quote_state_blocked, source_denies_value

VERSION = "parlay-v2.2"
PLAYABLE, RESEARCH, NO_BET = "PLAYABLE", "RESEARCH", "NO BET"
Row = Mapping[str, Any]
MAX_LEGS = 12
EVENT_FIELDS = ("event", "event_name", "public_event", "matchup", "game", "unique_event_key")
CHOICE_FIELDS = ("selection", "pick", "prediction", "public_pick", "selected_pick", "unique_pick_key")
BOOK_FIELDS = ("sportsbook", "book", "bookmaker", "site", "verified_book", "quote_book", "provider_book", "best_bookmaker")


def _norm(row: Row, *fields: str) -> str:
    return first_value(row, *fields).casefold()


def _books(row: Row) -> set[str]:
    # A contradictory update invalidates the old price for every named
    # book, but cannot itself establish a valid replacement.
    return {_norm(row, field) for field in BOOK_FIELDS} - {""} or {""}


def event_key(row: Row) -> str:
    return _norm(row, "event_id", "manual_event_id", "provider_event_id", "game_id", "match_id", *EVENT_FIELDS)


model_probability = calibrated_probability
decimal_price = decimal_odds


def _contract(row: Row) -> tuple:
    canonical = canonical_market_row(row)
    kind = market_name(first_value(row, "market_type", "market", "bet_type", "normalized_market") or market_type(row))
    choice = first_value(row, *CHOICE_FIELDS)
    side = quote_selection({"market_type": kind, "selection": choice}).casefold()
    participant = ()
    if kind == "team_total":
        participant = (_norm(row, "team", "selection_team"),)
    if kind == "player_prop":
        participant = (_norm(row, "player", "player_name"), _norm(row, "prop_name", "stat_type"))
    return (event_key(row), _norm(row, "sport"), kind, participant,
            _norm(row, "period", "market_period"), side, number(canonical.get("line")))


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def selection_key(row: Row) -> str:
    return _digest(_contract(row))


def ticket_key(rows: Iterable[Row]) -> str:
    """A quote must identify the selections (including exact lines), not just the fixtures."""
    return ticket_identity(rows)["ticket_id"]


def ticket_identity(rows: Iterable[Row]) -> dict:
    """Attach both fields to a receipt so bounded search can directly locate its legs.

    The stable ticket digest alone cannot be inverted. The selection list
    hints where to look, but never substitutes for a matching digest.
    """
    keys = sorted(selection_key(row) for row in rows)
    return {"ticket_id": _digest(keys), "selection_keys": keys}


def _matchup(label: str) -> set[str]:
    return set(re.split(r"\s+(?:vs?\.?|@|at|contra)\s+", label))


def participants(row: Row) -> frozenset[str]:
    names = _matchup(_norm(row, *EVENT_FIELDS))
    return frozenset(filter(None, [*names, _norm(row, "home_team", "home"), _norm(row, "away_team", "away"),
                                   _norm(row, "team"), _norm(row, "player", "player_name")]))


@dataclass(frozen=True)
class _Leg:
    row: Row
    contract: tuple
    key: str
    label: str
    participants: frozenset[str]
    dependency: bool
    book: str
    p: float
    price: float
    lower: float | None
    upper: float | None
    issues: tuple[str, ...]


def _leg(row: Row, now: datetime) -> _Leg:
    contract = _contract(row)
    p, price = model_probability(row), decimal_price(row)
    issues = []
    if not contract[0] or not contract[-2]:
        issues.append("missing event or selection")
    if len(_books(row)) != 1:
        issues.append("conflicting sportsbook")
    if not p or not price:
        issues.append("missing or invalid probability or price")
    elif p * price <= 1:
        issues.append("non-positive leg EV")
    for key in ("model_market_edge", "edge", "expected_value_per_unit", "profit_expected_value",
                "expected_value", "ev", "EV"):
        supplied = first_value(row, key)
        if supplied and (number(supplied.removesuffix("%")) or 0) <= 0:
            issues.append("source declined leg value")
            break
    statuses = " ".join(_norm(row, k) for k in (
        "learning_status", "consumer_action", "recommended_action", "data_issue_reason",
        "official_status_label", "final_action", "final_decision", "bet_status", "market_status", "odds_status",
    ))
    if re.search(r"\b(blocked|stale|research|no play|no bet|avoid|rejected|pass|suspended|expired|closed|"
                 r"cancelled|watchlist|watch only|settled)\b", re.sub("[-_]", " ", statuses)):
        issues.append("source restricted selection")
    if any(_norm(row, key) in TRUE for key in ("stale_line", "odds_stale", "event_started", "is_live",
                                                 "duplicate_quote", "report_accounting_quarantined")):
        issues.append("invalid pre-event selection")
    for fields, mode in ((PRICE_TIMES, "quote"), (START_FIELDS, "event"), (("expires_at_utc",), "expiry")):
        stamp = first_value(row, *fields)
        if stamp:
            t = utc_time(stamp)
            invalid = not t or any(utc_time(row[k]) != t for k in fields if first_value(row, k))
            if invalid or (mode == "quote" and not timedelta(0) <= now - t < MAX_AGE) or (mode != "quote" and t <= now):
                issues.append(f"stale or invalid leg {mode}")
    lower = probability(row.get("probability_lower"))
    if first_value(row, "probability_lower") and (lower is None or p is None or lower > p):
        issues.append("invalid leg uncertainty")
    upper = probability(row.get("probability_upper"))
    if first_value(row, "probability_upper") and (upper is None or p is None or upper < p):
        issues.append("invalid leg uncertainty")
    dependency = any(_norm(row, key) not in {"", "false", "0", "no", "independent check required"}
                     for key in ("correlation_warning", "same_game_correlation", "injury_dependency",
                                 "weather_dependency", "lineup_dependency", "market_dependency", "dependency_group"))
    return _Leg(row, contract, _digest(contract), _norm(row, *EVENT_FIELDS), participants(row), dependency,
                _norm(row, *BOOK_FIELDS), p or 0.0, price or 0.0, lower, upper, tuple(issues))


def _cross_market_conflict(a: _Leg, b: _Leg) -> str | None:
    """Logical constraints for two full-event markets on the same score."""
    if a.contract[4] != b.contract[4]:
        return None
    if a.contract[2] == "moneyline" and b.contract[2] in {"spread", "run_line"}:
        winner, side, handicap = a.contract[-2], b.contract[-2], b.contract[-1]
        if winner == side:
            # Winning outright implies covering a positive handicap, and
            # covering a negative handicap implies winning outright.
            return "overlapping exposure"
        opponents = {winner, side}
        if handicap is not None and handicap <= 0 and (
                opponents == {"home", "away"} or opponents == _matchup(a.label)):
            return "mutually exclusive selections"
    if a.contract[2] == "team_total" and b.contract[2] == "total":
        team_side, team_line = a.contract[-2:]
        game_side, game_line = b.contract[-2:]
        if team_line is not None and game_line is not None and team_line >= game_line:
            if team_side == "over" and game_side == "under":
                return "mutually exclusive selections"
            if team_side == game_side:
                return "overlapping exposure"
    return None


def _exposure(legs: list[_Leg]) -> tuple[str, list[str]]:
    same, shared = False, any(l.dependency for l in legs)
    errors = []
    for a, b in itertools.combinations(legs, 2):
        if a.contract[0] != b.contract[0] and not (a.label and a.label == b.label):
            shared |= bool(a.participants & b.participants)
            continue
        same = True
        start_a = utc_time(first_value(a.row, *START_FIELDS))
        start_b = utc_time(first_value(b.row, *START_FIELDS))
        if (a.contract[:2] != b.contract[:2] or (start_a and start_b and start_a != start_b)
                or (a.label and b.label and a.label != b.label and _matchup(a.label) != _matchup(b.label))):
            errors.append("conflicting event identity or start")
        conflict = _cross_market_conflict(a, b) or _cross_market_conflict(b, a)
        if conflict:
            errors.append(conflict)
        if a.contract[1:] == b.contract[1:]:
            errors.append("duplicate selection")
        elif a.contract[2:5] == b.contract[2:5]:
            kind = a.contract[2]
            side_a, line_a = a.contract[-2:]
            side_b, line_b = b.contract[-2:]
            if kind == "moneyline":
                errors.append("mutually exclusive selections")
            elif side_a == side_b:
                errors.append("overlapping exposure")
            elif line_a is not None and line_b is not None:
                if {side_a, side_b} == {"over", "under"}:
                    if (line_a >= line_b if side_a == "over" else line_b >= line_a):
                        errors.append("mutually exclusive selections")
                elif kind in {"spread", "run_line"} and line_a + line_b <= 0:
                    errors.append("mutually exclusive selections")
    return ("same-game correlated" if same else "shared exposure" if shared else "independent product"), errors


def _identifies(record: Row, key: str, legs: list[_Leg]) -> bool:
    if record.get("ticket_id") != key:
        return False
    for field in ("leg_event_ids", "event_ids", "selection_keys"):
        if field not in record:
            continue
        supplied = record[field]
        expected = [l.key if field == "selection_keys" else l.contract[0] for l in legs]
        if (not isinstance(supplied, (list, tuple)) or len(supplied) != len(expected)
                or sorted(str(x).casefold() for x in supplied) != sorted(expected)):
            return False
    return True


def _evidence(joint: Row, key: str, legs: list[_Leg], dependent: bool, now: datetime) -> tuple:
    """Fréchet bounds apply even when the joint model is validated."""
    p = probability(joint.get("probability"))
    lower = probability(joint.get("probability_lower"))
    upper = probability(joint.get("probability_upper"))
    t = utc_time(joint.get("modeled_at_utc"))
    method = joint.get("method")
    if not (_identifies(joint, key, legs) and joint.get("validated") is True
            and first_value(joint, "validation_id") and first_value(joint, "model_version")
            and t and timedelta(0) <= now - t < MAX_AGE and p and lower and lower <= p
            and (not first_value(joint, "probability_upper") or (upper and p <= upper))
            and method in ("independent", "conditional")
            and p + 1e-12 >= sum(l.p for l in legs) - len(legs) + 1 and p <= min(l.p for l in legs)):
        return None, None
    for leg in legs:
        for field in ("prediction_timestamp", "predicted_at_utc", "forecast_created_at"):
            if first_value(leg.row, field):
                forecast = utc_time(leg.row[field])
                if forecast is None or forecast > t:
                    return None, None
    if method == "independent":
        if dependent or not math.isclose(p, math.prod(l.p for l in legs), rel_tol=1e-12):
            return None, None
        p = math.prod(l.p for l in legs)
    else:
        for a, b in itertools.combinations(legs, 2):
            # For a single total X with L < U, either X > L or X < U
            # is certain. Hence their intersection has mass P(A)+P(B)-1.
            # Disjoint opposite sides are already blocked by _exposure.
            if (a.contract[:5] == b.contract[:5] and a.contract[2] in {"total", "team_total", "player_prop"}
                    and {a.contract[-2], b.contract[-2]} == {"over", "under"}
                    and p > a.p + b.p - 1 + 1e-12):
                return None, None
    return p, min(p, lower)


def _receipt(ticket: Row, key: str, legs: list[_Leg], now: datetime) -> tuple:
    book = _norm(ticket, "sportsbook")
    price = decimal_odds(ticket)
    observed = utc_time(first_value(ticket, *PRICE_TIMES))
    mode = _norm(ticket, "source_mode")
    methods = {_norm(ticket, k) for k in ("verification_method", "price_verification_method")} - {""}
    manual = (mode == "manual_verified" and ticket.get("manual_attestation") is True
              and methods <= {"manual", "operator", "manual_entry", "manual_verified"}
              and not _denied(ticket, "operator_attestation", "price_attested"))
    provider = (mode == "provider" and ticket.get("provider_verified") is True and first_value(ticket, "provider")
                and methods <= {"provider", "automated_provider"}
                and not _denied(ticket, "current_provider_verified")
                and not _contradicts(ticket, first_value(ticket, "provider"), "odds_provider", "api_provider"))
    if not (_identifies(ticket, key, legs) and book and all(l.book == book for l in legs)
            and price and (manual or provider) and observed and timedelta(0) <= now - observed < MAX_AGE):
        return None, {}
    # The combined quote can be withdrawn even while every leg remains open.
    if (quote_state_blocked(ticket)[0] or provider_match_denied(ticket) or _restriction(ticket)
            or source_denies_value(ticket) or _contradicts(ticket, mode, "report_source_mode")):
        return None, {}
    # A ticket covers several events. Its pre-event window ends at the first start.
    starts = [utc_time(first_value(leg.row, *START_FIELDS)) for leg in legs]
    if not starts or any(t is None or t <= now for t in starts):
        return None, {}
    first_start = min(starts)
    if any(utc_time(ticket[k]) != first_start for k in START_FIELDS if first_value(ticket, k)):
        return None, {}
    # A quote on an older market snapshot must be refreshed before it can
    # bind to a later line or price, even when both snapshots are recent.
    if any((timestamp := utc_time(first_value(leg.row, *PRICE_TIMES))) and timestamp > observed
           for leg in legs):
        return None, {}
    if (any(_norm(ticket, k) not in {"", book} for k in BOOK_FIELDS)
            or any(utc_time(ticket[k]) != observed for k in PRICE_TIMES if first_value(ticket, k))
            or any(_norm(ticket, k) not in {"", "0", "no", "false"} for k in (
                "estimated_price", "estimated_parlay_price", "is_estimate", "is_estimated", "is_demo", "synthetic",
                "fallback_used", "is_live", "synthetic_fixture", "stale", "stale_line", "expired",
                "is_synthetic", "demo", "demo_data", "is_demo_data", "is_fixture", "live", "in_play"))
            or any(_norm(ticket, k) not in {"", "exact", "sportsbook", "sportsbook_returned_parlay_price"}
                   for k in ("price_source", "pricing_source"))
            or _denied(ticket, "price_verified", "quote_matched", "odds_verified", "line_verified",
                       "market_verified", "odds_value_supported")
            or any(_norm(ticket, k) not in {"", "open", "active", "verified", "available"}
                   for k in ("status", "market_status", "price_status", "odds_status", "line_status",
                             "ticket_status", "quote_status"))):
        return None, {}
    expiry = min(observed + MAX_AGE, first_start)
    if first_value(ticket, "expires_at_utc"):
        supplied = utc_time(ticket.get("expires_at_utc"))
        if not supplied or supplied <= now:
            return None, {}
        expiry = min(expiry, supplied)
    return price, {"sportsbook": first_value(ticket, "sportsbook"), "price_timestamp": observed.isoformat(),
                   "expires_at_utc": expiry.isoformat(), "source_mode": ticket["source_mode"]}


def _contributions(legs: list[_Leg], joint_p: float, independent: bool, now: datetime,
                   receipts: Mapping[str, Row], evidence: Mapping[str, Row]) -> list[dict]:
    rows = []
    for i, leg in enumerate(legs):
        rest = legs[:i] + legs[i + 1:]
        # Removing a leg invalidates the full-ticket receipt and may require a new joint model.
        p = math.prod(l.p for l in rest) if independent or len(rest) == 1 else None
        quoted = None
        if len(rest) > 1 and (receipts or evidence):
            key = _key(rest)
            if key in receipts:
                quoted, _ = _receipt(receipts[key], key, rest, now)
            if key in evidence:
                rating, _ = _exposure(rest)
                subset, _ = _evidence(evidence[key], key, rest, rating != "independent product", now)
                # P(all) cannot exceed P(all except i), nor can the
                # probability of their difference exceed P(leg i loses).
                if subset and joint_p <= subset <= joint_p + 1 - leg.p:
                    p = subset
        price = quoted or (math.prod(l.price for l in rest) if independent or len(rest) == 1 else None)
        rows.append({
            "selection_key": leg.key, "probability": leg.p, "probability_lower": leg.lower,
            "probability_upper": leg.upper, "price": leg.price, "single_ev": leg.p * leg.price - 1,
            "without_probability": p, "without_price": price,
            "without_price_estimated": bool(price and not quoted and len(rest) > 1),
            "without_ev": p * price - 1 if p and price else None,
            "conditional_probability": min(1.0, joint_p / p) if p else None,
            "probability_cost": p - joint_p if p else None,
        })
    return rows


def _evaluate(legs: list[_Leg], now: datetime, key: str, ticket: Row, joint: Row,
              receipts: Mapping[str, Row], evidence: Mapping[str, Row]) -> dict:
    rating, errors = _exposure(legs)
    errors += [reason for leg in legs for reason in leg.issues]
    base = {"version": VERSION, "ticket_id": key, "correlation_rating": rating,
            "items": [dict(l.row, _ml_price=l.price, _ml_conf=l.p) for l in legs],
            "status": NO_BET, "confidence": None, "price": None, "estimated_ev": None,
            "fair_odds": None, "implied_probability": None, "estimated_price": True,
            "weakest_leg": None, "contributions": []}
    if not 2 <= len(legs) <= MAX_LEGS:
        errors.append("unsupported leg count")
    # A stale or malformed conditional forecast still signals dependence.
    # Never substitute an independence product for that forecast.
    if rating == "independent product" and joint.get("method") == "conditional":
        base["correlation_rating"] = rating = "modeled dependence"
    dependent = rating != "independent product"
    modeled, lower = _evidence(joint, key, legs, dependent, now) if joint and not errors else (None, None)
    if dependent and not modeled:
        errors.append("joint probability unavailable")
    if errors:
        return dict(base, reasons=list(dict.fromkeys(errors)))
    conditional = modeled and joint["method"] == "conditional"
    p = modeled or math.prod(l.p for l in legs)
    quoted, receipt = _receipt(ticket, key, legs, now) if ticket else (None, {})
    price = quoted or (None if conditional else math.prod(l.price for l in legs))
    if not p or not math.isfinite(1 / p) or (price and not math.isfinite(price)):
        return dict(base, reasons=["invalid combined probability or price"])
    reasons = []
    if not modeled:
        reasons.append("validated joint probability and uncertainty required")
    if not quoted:
        reasons.append("fresh exact sportsbook ticket required")
    if quoted:
        from .market_optimizer_preview import score_market_row, PLAYABLE_VALUE
        checked = [score_market_row(l.row, now=now) for l in legs]
        if any(c["final_action"] != PLAYABLE_VALUE or c["risk_level"] not in ("LOW", "MEDIUM") for c in checked):
            errors.append("individual leg verification failed")
        else:
            expiry = min(utc_time(c["expires_at_utc"]) for c in [*checked, receipt])
            if modeled:
                expiry = min(expiry, utc_time(joint["modeled_at_utc"]) + MAX_AGE)
            receipt["expires_at_utc"] = expiry.isoformat()
    ev = price * p - 1 if price else None
    conservative = price * lower - 1 if price and lower else None
    if ev is not None and ev <= 0:
        errors.append("non-positive combined EV")
    if conservative is not None and conservative <= 0:
        errors.append("non-positive uncertainty-adjusted EV")
    contributions = _contributions(legs, p, not conditional, now, receipts, evidence)
    # Compare exact reduced tickets when all are priced. Otherwise name
    # the weakest standalone leg and never divide a sportsbook ticket price.
    exact_rest = all(c["without_ev"] is not None and not c["without_price_estimated"] for c in contributions)
    weakest = min(range(len(legs)), key=lambda i: (
        -contributions[i]["without_ev"] if exact_rest else contributions[i]["single_ev"], legs[i].key))
    for c in contributions:
        c["ev_contribution"] = ev - c["without_ev"] if ev is not None and c["without_ev"] is not None else None
    return dict(base, **receipt, status=NO_BET if errors else RESEARCH if reasons else PLAYABLE,
                reasons=errors + reasons, price=price, estimated_price=not quoted, confidence=p,
                probability_lower=lower, model_version=joint.get("model_version") if modeled else None,
                validation_id=joint.get("validation_id") if modeled else None, estimated_ev=ev,
                uncertainty_adjusted_ev=conservative, implied_probability=1 / price if price else None,
                fair_odds=1 / p, break_even_price=1 / p, robust_break_even_price=1 / lower if lower else None,
                price_sensitivity=p, contributions=contributions,
                return_stddev=price * math.sqrt(p * (1 - p)) if price else None,
                weakest_leg=weakest, weakest_basis="removal" if exact_rest else "standalone",
                best_single_ev=max(c["single_ev"] for c in contributions))


def _key(legs: list[_Leg]) -> str:
    return _digest(sorted(l.key for l in legs))


def analyze_parlay(rows: Iterable[Row], *, now: datetime | None = None, ticket: Row | None = None,
                   joint: Row | None = None, removal_tickets: Iterable[Row] = (),
                   removal_joints: Iterable[Row] = ()) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("timezone-aware observation time required")
    bounded = itertools.islice(rows, MAX_LEGS + 1)
    legs = sorted((_leg(row, now) for row in bounded), key=lambda l: l.key)
    return _evaluate(legs, now, _key(legs), ticket or {}, joint or {},
                     latest_tickets(removal_tickets), latest_joints(removal_joints))


def _latest(rows: list[Row], times: tuple) -> Row | None:
    """Conflicting simultaneous observations and missing ordering are unsafe."""
    if len(rows) == 1 or all(row == rows[0] for row in rows[1:]):
        return rows[0]
    observations = [(utc_time(first_value(row, *times)), row) for row in rows]
    if any(t is None or any(utc_time(row[k]) != t for k in times if first_value(row, k))
           for t, row in observations):
        return None
    last = max(t for t, _ in observations)
    latest = [r for t, r in observations if t == last]
    return latest[0] if all(r == latest[0] for r in latest[1:]) else None


def _index(rows: Iterable[Row], times: tuple) -> dict[str, Row]:
    grouped = defaultdict(list)
    for row in rows:
        grouped[first_value(row, "ticket_id")].append(row)
    return {key: latest for key, observations in grouped.items() if (latest := _latest(observations, times))}


def latest_tickets(rows: Iterable[Row]) -> dict[str, Row]:
    return _index(rows, PRICE_TIMES)


def latest_joints(rows: Iterable[Row]) -> dict[str, Row]:
    return _index(rows, ("modeled_at_utc",))


def _candidates(rows: Iterable[Row], now: datetime, include_rejected: bool) -> list[_Leg]:
    # Resolve replacements *before* dropping declined prices. Interleave
    # events to avoid spending the whole budget on a pile of alternate lines.
    grouped = defaultdict(list)
    for row in rows:
        key = selection_key(row)
        for book in _books(row):
            grouped[key, book].append(row)
    current = [_leg(latest, now) for (_, book), group in grouped.items()
               if (latest := _latest(group, PRICE_TIMES)) and book == _norm(latest, *BOOK_FIELDS)]
    ordered = sorted(current, key=lambda l: (bool(l.issues), -(l.p * l.price), -l.p, l.key, l.book))
    by_depth = defaultdict(list)
    counts = defaultdict(int)
    for leg in ordered:
        if include_rejected or not leg.issues:
            event = leg.contract[0]
            by_depth[counts[event]].append(leg)
            counts[event] += 1
    return [leg for group in by_depth.values() for leg in group]


def _quoted_candidates(eligible: list[_Leg], quotes: Mapping[str, Mapping[str, Row]],
                       models: Mapping[str, Row], sizes: set[int], anchor: str | None, now: datetime):
    """Locate exact combinations in linear time per receipt, without scanning the power set."""
    by_selection = {(leg.book, leg.key): leg for leg in eligible}
    by_event = defaultdict(list)
    for leg in eligible:
        by_event[leg.book, leg.contract[0]].append(leg)
    for book in sorted(quotes):
        for key, ticket in sorted(quotes[book].items()):
            keys = ticket.get("selection_keys", models.get(key, {}).get("selection_keys"))
            if keys is None:
                # An older receipt may give event IDs. Only try this shortcut
                # when the events identify one possible set of legs at this
                # book. The full selection digest is still mandatory.
                events = ticket.get("leg_event_ids", ticket.get("event_ids"))
                if not isinstance(events, (list, tuple)) or len(events) not in sizes:
                    continue
                groups = [by_event[book, event] for event in {str(e).casefold() for e in events}]
                if sum(map(len, groups)) != len(events):
                    continue
                keys = [leg.key for group in groups for leg in group]
            if not isinstance(keys, (list, tuple)) or len(keys) not in sizes:
                continue
            keys = sorted(str(k).casefold() for k in keys)
            if ((anchor is not None and anchor not in keys) or len(set(keys)) != len(keys)
                    or _digest(keys) != key or any((book, k) not in by_selection for k in keys)):
                continue
            legs = [by_selection[book, k] for k in keys]
            if not any(leg.issues for leg in legs) and _receipt(ticket, key, legs, now)[0]:
                yield legs


def search_parlays(rows: Iterable[Row], *, sizes=(2, 3, 4, 5), now: datetime | None = None,
                   tickets: Iterable[Row] = (), joints: Iterable[Row] = (), budget=5000, limit=20,
                   include_rejected=False, anchor_key: str | None = None) -> list[dict]:
    """Evaluate identifiable current tickets first, then round-robin the requested sizes.

    Attach ticket_identity(rows) to each receipt for guaranteed lookup when
    the quoted set fits the budget. Digests with no leg identifiers remain
    eligible through the general search. Exhaustive whenever the space fits.
    Rank validated tickets by conservative value. Compare research
    estimates by EV per unit of return volatility, because
    multiplying positive gross expected returns mechanically rewards longer
    combinations. Ties favor fewer legs. No estimated price can qualify.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("timezone-aware observation time required")
    grouped_tickets = defaultdict(list)
    for ticket in tickets:
        for book in _books(ticket):
            grouped_tickets[book].append(ticket)
    quotes = {book: latest_tickets(group) for book, group in grouped_tickets.items()}
    models = latest_joints(joints)
    eligible = _candidates(rows, now, include_rejected)
    requested = {n for n in sizes if 2 <= n <= MAX_LEGS}

    def combinations(n):
        if anchor_key is None:
            yield from itertools.combinations(eligible, n)
            return
        others = [leg for leg in eligible if leg.key != anchor_key]
        for anchor in eligible:
            if anchor.key == anchor_key:
                for rest in itertools.combinations(others, n - 1):
                    yield (anchor, *rest)

    def ordered_combinations():
        evaluated = set()
        if quotes:
            for legs in _quoted_candidates(eligible, quotes, models, requested, anchor_key, now):
                evaluated.add(tuple((leg.book, leg.key) for leg in legs))
                yield legs
        streams = [combinations(n) for n in sorted(requested)]
        for group in itertools.zip_longest(*streams):
            for combo in group:
                if combo is not None:
                    legs = sorted(combo, key=lambda l: l.key)
                    if not evaluated or tuple((l.book, l.key) for l in legs) not in evaluated:
                        yield legs

    def candidates():
        for legs in itertools.islice(ordered_combinations(), max(0, budget)):
            key = _key(legs)
            receipts = quotes.get(legs[0].book, {})
            result = _evaluate(legs, now, key, receipts.get(key, {}), models.get(key, {}), receipts, models)
            if include_rejected or result["status"] != NO_BET:
                yield result

    def rank(r):
        priority = {PLAYABLE: 0, RESEARCH: 1, NO_BET: 2}[r["status"]]
        if r["status"] == PLAYABLE:
            score = r["uncertainty_adjusted_ev"]
        elif r.get("return_stddev"):
            score = r["estimated_ev"] / r["return_stddev"]
        else:
            score = -math.inf
        return priority, -score, len(r["items"]), r["ticket_id"]

    return heapq.nsmallest(limit, candidates(), key=rank)
