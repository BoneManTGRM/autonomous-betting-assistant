from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from autonomous_betting_agent import market_optimizer_preview as optimizer
from autonomous_betting_agent.market_optimizer_preview import PLAYABLE_VALUE, WAIT_FOR_BETTER_ODDS, WATCH_ONLY, parse_csv_text
from autonomous_betting_agent.market_quote import QUOTE_FIELDS, market_name, number
from autonomous_betting_agent.row_normalizer import clean_key, safe_text
from autonomous_betting_agent.subscriber_exposure import Exposure, index_ledger

MARKET_HEADER = (
    "event_id,event,sport,sportsbook,market_type,selection,line,decimal_odds,model_probability,"
    "sports_analysis_supported,model_probability_source,event_start_utc,price_timestamp,source_mode,"
    "verification_method,manual_attestation\n"
)
SCHEMA_VERSION = "subscriber_intelligence_v1"
PREVIEW_ONLY = "PREVIEW ONLY"
FORBIDDEN = "FORBIDDEN"
READY = "SUBSCRIBER REPORTS READY"
REVIEW = "REVIEW REQUIRED"
BLOCKED = "BLOCKED"
PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"

BET = "BET"
WATCH = "WATCH"
WAIT = "WAIT FOR BETTER ODDS"
NO_BET = "NO BET"

RISK_LEVELS = {"conservative", "balanced", "aggressive"}
PLAN_LIMITS = {
    "starter": {"max_daily_reports": 1, "max_daily_picks": 3, "max_subscribers": 20},
    "pro": {"max_daily_reports": 3, "max_daily_picks": 8, "max_subscribers": 50},
    "influencer": {"max_daily_reports": 10, "max_daily_picks": 25, "max_subscribers": 250},
    "admin": {"max_daily_reports": 999, "max_daily_picks": 999, "max_subscribers": 9999},
}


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


def parse_json_object(json_text: str | None) -> dict[str, Any]:
    text = _text(json_text)
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {"parse_error": "invalid_json"}
    return value if isinstance(value, dict) else {"parse_error": "json_root_not_object"}


def _cell(value: Any) -> Any:
    return ";".join(str(item) for item in value) if isinstance(value, (list, tuple)) else value


def _csv_value(value: Any) -> Any:
    value = _cell(value)
    if isinstance(value, str) and value.lstrip().startswith(("=", "-", "+", "@")):
        # Keep valid signed numeric lines numeric. Escape spreadsheet expressions.
        try:
            float(value)
        except ValueError:
            return "'" + value
    return value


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
            writer.writerow({field: _csv_value(row.get(field, "")) for field in fieldnames})
    return output.getvalue()


def split_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        return [_text(item).lower() for item in value if _text(item)]
    text = _text(value).lower()
    if not text:
        return []
    return [item.strip() for item in text.replace(";", ",").split(",") if item.strip()]


def normalize_risk(value: Any) -> str:
    risk = _text(value).lower()
    return {"": "balanced", "medium": "balanced", "low": "conservative", "high": "aggressive"}.get(risk, risk)


def profile_id(profile: Mapping[str, Any], index: int = 0) -> str:
    for key in ("subscriber_id", "id", "email", "name"):
        if key in profile:
            return _text(profile[key])
    return ""


def _number(profile: Mapping[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        value = profile.get(key)
        if value is None or str(value).strip() == "":
            continue
        try:
            number = float(str(value))
        except (ValueError, OverflowError):
            return -1.0
        return number if math.isfinite(number) else -1.0
    return default


def normalize_profile(profile: Mapping[str, Any], index: int = 0) -> dict[str, Any]:
    """Normalize once without turning explicit false or zero into a positive default."""
    risk = normalize_risk(profile.get("risk_level") or profile.get("risk_tolerance"))
    plan = _text(profile.get("plan")).lower() or "starter"
    bankroll = _number(profile, "bankroll", "bankroll_size")
    limit = _number(profile, "max_daily_bets", default=float(PLAN_LIMITS.get(plan, PLAN_LIMITS["starter"])["max_daily_picks"]))
    max_stake = _number(profile, "max_stake_per_bet", "max_stake",
                        default=bankroll * {"conservative": 0.01, "balanced": 0.02, "aggressive": 0.03}.get(risk, 0.0))
    flag = str(profile.get("enabled", True)).strip().lower()
    enabled = {"true": True, "1": True, "yes": True, "enabled": True,
               "false": False, "0": False, "no": False, "disabled": False}.get(flag)
    normalized = {
        "subscriber_id": profile_id(profile, index),
        "name": _text(profile.get("name") or profile.get("subscriber_name")) or profile_id(profile, index),
        "enabled": enabled,
        "plan": plan,
        "bankroll": bankroll,
        "risk_level": risk,
        "preferred_sports": split_list(profile.get("preferred_sports") or profile.get("sports")),
        "sportsbooks": split_list(profile.get("sportsbooks") or profile.get("books") or profile.get("casinos")),
        "preferred_bet_types": split_list(profile.get("preferred_bet_types") or profile.get("bet_types") or profile.get("markets")),
        "max_daily_bets": int(limit) if limit.is_integer() else -1,
        "max_stake_per_bet": max_stake,
        "parlay_preference": _text(profile.get("parlay_preference") or profile.get("single_or_parlay") or "single").lower(),
        "profit_goal": _number(profile, "profit_goal"),
        "avoid_list": split_list(profile.get("avoid_list")),
        "partner": _text(profile.get("partner") or profile.get("affiliate") or "direct"),
    }
    normalized["profile_hash"] = stable_hash("profile", normalized, 18)
    return normalized


def market_rows_from_report(report: Mapping[str, Any] | None, rows: Sequence[Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    # Both raw CSV and saved optimizer reports must survive the same current checks.
    source = rows or (report or {}).get("market_hunter_rows") or []
    now = datetime.now(timezone.utc)
    scored = [optimizer.score_market_row(row, now=now) for row in source]
    optimizer.reconcile_quotes(scored)
    return scored


def row_action(row: Mapping[str, Any]) -> str:
    return {PLAYABLE_VALUE: BET, WATCH_ONLY: WATCH, WAIT_FOR_BETTER_ODDS: WAIT}.get(row.get("final_action"), NO_BET)


def _filter_reason(profile: Mapping[str, Any], row: Mapping[str, Any], *, leg=False) -> str:
    if profile.get("enabled") is not True:
        return "subscriber disabled"
    sports = profile.get("preferred_sports")
    if sports and row["sport"].lower() not in sports:
        return "sport not preferred"
    if row["sportsbook"].lower() not in (profile.get("sportsbooks") or []):
        return "sportsbook unavailable to subscriber"
    bet_types = profile.get("preferred_bet_types")
    if bet_types and row["market_type"] not in {market_name(kind) for kind in bet_types}:
        return "bet type not preferred"
    if not leg and profile.get("parlay_preference") == "parlay":
        return "parlay only; single excluded"
    if profile.get("avoid_list"):
        subjects = " ".join(_text(row.get(k)).lower() for k in (
            "event", "sport", "league", "selection", "market_type", "sportsbook", "player", "prop_name", "team",
        ))
        if any(item in subjects for item in profile["avoid_list"]):
            return "subscriber avoid-list match"
    if row_action(row) == NO_BET:
        return row["why_fail"] or "odds/value gate failed"
    if row_action(row) == BET:
        if (number(profile.get("max_daily_bets")) or 0) <= 0:
            return "max daily bet limit"
        allowed = {
            "conservative": {optimizer.LOW},
            "balanced": {optimizer.LOW, optimizer.MEDIUM},
            "aggressive": {optimizer.LOW, optimizer.MEDIUM, optimizer.HIGH},
        }
        if row["risk_level"] not in allowed.get(profile.get("risk_level"), set()):
            return "risk level not allowed"
        if not stake_for_profile(profile, row):
            return "stake limit reached"
    return "eligible"


def filter_reason(profile: Mapping[str, Any], row: Mapping[str, Any]) -> str:
    return _filter_reason(profile, optimizer.score_market_row(row))


def stake_for_profile(profile: Mapping[str, Any], row: Mapping[str, Any]) -> float:
    bankroll = number(profile.get("bankroll")) or 0.0
    limit = number(profile.get("max_stake_per_bet")) or 0.0
    fraction = number(row.get("suggested_stake_fraction")) or 0.0
    multiplier = {"conservative": 0.75, "balanced": 1.0, "aggressive": 1.25}.get(profile.get("risk_level"), 0.0)
    # Ignore optimizer units, which were computed for the operator's bankroll.
    amount = max(0.0, min(bankroll * fraction * multiplier, bankroll, limit))
    return min(round(amount, 6), limit, bankroll) if amount > 0 else 0.0


def _personalize_row(profile: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    reason = _filter_reason(profile, row)
    action = row_action(row) if reason == "eligible" else NO_BET
    return {
        "subscriber_id": profile.get("subscriber_id"),
        "subscriber_name": profile.get("name"),
        "partner": profile.get("partner"),
        "plan": profile.get("plan"),
        "risk_level": profile.get("risk_level"),
        **{k: row[k] for k in (
            *QUOTE_FIELDS, "event_id", "event", "sport", "league", "sportsbook", "market_type", "selection",
            "decimal_odds", "minimum_playable_odds", "model_probability", "calibrated_probability",
            "implied_probability", "ev",
        )},
        "confidence": row["calibrated_probability"],
        "edge": row["calibrated_edge"],
        "risk_label": row["risk_level"],
        "risk_score": {optimizer.LOW: 1, optimizer.MEDIUM: 2, optimizer.HIGH: 3}[row["risk_level"]],
        "source_action": row_action(row),
        "personal_action": action,
        "filter_reason": reason,
        "recommended_stake": stake_for_profile(profile, row) if action == BET else 0.0,
        "why": row["why_value"] if action == BET else "",
        "why_not": row["why_fail"] if reason == "eligible" else reason,
    }


def validate_subscriber_pick(profile: Mapping[str, Any], row: Mapping[str, Any]) -> str:
    """Recheck a single actionable row against current time, price math and subscriber limits."""
    if row.get("subscriber_id") != profile.get("subscriber_id") or row.get("personal_action") != BET:
        return "subscriber or action mismatch"
    if row.get("source_action") != BET:
        return "source did not approve this selection"
    if row.get("market_type") == "parlay":
        from .subscriber_parlays import validate_ticket
        reason = validate_ticket(profile, row)
        payload = {key: value for key, value in row.items() if key != "recommendation_id"}
        return reason or ("" if row.get("recommendation_id") == stable_hash("subrec", payload, 18)
                          else "recommendation changed")
    comparison = optimizer.score_market_row({**row, "risk_level": row.get("risk_label")})
    expected = _personalize_row(profile, comparison)
    if expected["personal_action"] != BET:
        return expected["filter_reason"] if expected["filter_reason"] != "eligible" else "value gate failed"
    # Recheck the selected offer, then verify the complete original row digest.
    expected.update(best_sportsbook=expected["sportsbook"], best_decimal_odds=expected["decimal_odds"])
    if any(row.get(key) != value for key, value in expected.items()):
        return "price, risk or stake changed"
    payload = {key: value for key, value in row.items() if key != "recommendation_id"}
    if row.get("recommendation_id") != stable_hash("subrec", payload, 18):
        return "recommendation changed"
    return ""


def _personalize_scored(profile: Mapping[str, Any], markets: Sequence[Mapping[str, Any]],
                        history: Sequence[Mapping[str, Any]] = (), *, tickets=(), joints=()) -> dict[str, Any]:
    rows = [_personalize_row(profile, market) for market in markets]
    if profile.get("parlay_preference") in {"both", "parlay"}:
        from .subscriber_parlays import reviews
        rows.extend(reviews(profile, markets, tickets=tickets, joints=joints))
    # Rank only accessible offers. A higher price at a different book cannot
    # displace the best matching offer the subscriber can actually use.
    best_quotes = {}
    eligible = [row for row in rows if row["personal_action"] == BET]
    ranked = sorted(eligible, key=lambda r: (r["ev"], r["decimal_odds"], r["edge"]), reverse=True)
    selected_events = set()
    exposure = Exposure(profile, history)
    for row in ranked:
        contract = optimizer.contract_key(row)
        events = {e.casefold() for e in row.get("leg_event_ids", [row["event_id"]])}
        if contract in best_quotes:
            reason = "better or equivalent subscriber quote"
        elif events & selected_events:
            reason = "another selection for this event ranked higher"
        elif not (reason := exposure.reserve(row)):
            selected_events.update(events)
            best_quotes[contract] = row
            continue
        row.update(personal_action=WATCH, recommended_stake=0.0, filter_reason=reason, why="", why_not=reason)
    for row in rows:
        best = best_quotes.get(optimizer.contract_key(row), {})
        row.update(best_sportsbook=best.get("sportsbook"), best_decimal_odds=best.get("decimal_odds"))
        row["recommendation_id"] = stable_hash("subrec", row, 18)
    rows.sort(key=lambda r: (r["personal_action"] == BET, r["ev"] or 0), reverse=True)
    counts = Counter(row["personal_action"] for row in rows)
    return {
        "subscriber_id": profile.get("subscriber_id"),
        "subscriber_name": profile.get("name"),
        "enabled": profile.get("enabled"),
        "plan": profile.get("plan"),
        "risk_level": profile.get("risk_level"),
        "bankroll": profile.get("bankroll"),
        "report_row_count": len(rows),
        "unique_event_count": len({r["event_id"].casefold() for r in rows if r["event_id"]}),
        "bet_count": counts[BET],
        "watch_count": counts[WATCH],
        "wait_count": counts[WAIT],
        "no_bet_count": counts[NO_BET],
        "message": "NO BET — no qualifying offers for this subscriber." if not counts[BET] else "",
        "recommendations": rows,
        "exposure": exposure.summary(rows),
        "report_hash": stable_hash("subreport", {"profile": profile, "rows": rows}, 20),
    }


def personalize_for_subscriber(profile: Mapping[str, Any], market_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return _personalize_scored(profile, market_rows_from_report(None, market_rows))


def personalize_row(profile: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    return personalize_for_subscriber(profile, [row])["recommendations"][0]


def validate_profiles(profiles: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    ids = [_text(profile.get("subscriber_id")).casefold() for profile in profiles]
    checks = [
        check_row("profiles_present", "Subscriber profiles supplied", PASS if profiles else FAIL),
        check_row("subscriber_ids_unique", "Unique subscriber IDs",
                  PASS if len(ids) == len(set(ids)) else FAIL),
    ]
    for index, profile in enumerate(profiles, 1):
        # CSV exports must round-trip identities and access lists without reinterpretation.
        invalid = [key for key, value in profile.items()
                   if _csv_value(value) != _cell(value)]
        if profile["subscriber_id"].casefold() in {"", "global", "unknown_subscriber"}:
            invalid.append("subscriber_id")
        if profile["enabled"] is None:
            invalid.append("enabled")
        if profile["risk_level"] not in RISK_LEVELS:
            invalid.append("risk_level")
        if profile["parlay_preference"] not in {"single", "parlay", "both"}:
            invalid.append("parlay_preference")
        if profile["enabled"] and not profile["sportsbooks"]:
            invalid.append("sportsbooks")
        if not 0 <= profile["bankroll"] <= 2**53 - 1 or (profile["enabled"] and not profile["bankroll"]):
            invalid.append("bankroll")
        for key in ("max_daily_bets", "max_stake_per_bet", "profit_goal"):
            if profile[key] < 0 or profile[key] > 2**53 - 1:
                invalid.append(key)
        checks.append(check_row(f"profile_{index}", "Profile", FAIL if invalid else PASS,
                                details=", ".join(invalid)))
    return checks


def _in_workspace(rows, workspace: str) -> bool:
    return all(
        _text(value).lower() == workspace.lower()
        for row in rows for key, value in row.items()
        if clean_key(key) in {"workspace", "workspace_id", "test_window_id", "aba_test_window_id"}
    )


def import_profiles(csv_text: str, workspace: str | None = None) -> list[dict[str, Any]]:
    rows = parse_csv_text(csv_text)
    if workspace and not _in_workspace(rows, workspace):
        raise ValueError("workspace_id")
    profiles = [normalize_profile(row) for row in rows]
    errors = [f"{check['check_id']} {check['details']}".strip()
              for check in validate_profiles(profiles) if check["status"] == FAIL]
    if errors:
        raise ValueError(", ".join(errors[:5]))
    return profiles


def check_row(check_id: str, title: str, status: str, details: str = "", expected: Any = "", actual: Any = "") -> dict[str, Any]:
    return {"check_id": check_id, "title": title, "status": status, "details": details, "expected": expected, "actual": actual}


def summarize_checks(checks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    pass_count = len([row for row in checks or [] if row.get("status") == PASS])
    warn_count = len([row for row in checks or [] if row.get("status") == WARN])
    fail_count = len([row for row in checks or [] if row.get("status") == FAIL])
    if fail_count:
        status = BLOCKED
    elif warn_count:
        status = REVIEW
    else:
        status = READY
    return {"subscriber_status": status, "pass_count": pass_count, "warn_count": warn_count, "fail_count": fail_count}


def admin_summary(profiles: Sequence[Mapping[str, Any]], reports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    partner_counts = Counter(profile.get("partner") for profile in profiles)
    plan_counts = Counter(profile.get("plan") for profile in profiles)
    risk_counts = Counter(profile.get("risk_level") for profile in profiles)
    return {
        "subscriber_count": len(profiles),
        "enabled_count": sum(1 for profile in profiles if profile.get("enabled")),
        "partner_counts": dict(partner_counts),
        "plan_counts": dict(plan_counts),
        "risk_counts": dict(risk_counts),
        "total_bet_recommendations": sum(int(report.get("bet_count") or 0) for report in reports),
        "total_no_bet_rows": sum(int(report.get("no_bet_count") or 0) for report in reports),
    }


def flatten_reports(reports: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for report in reports or []:
        rows.extend(dict(row) for row in report.get("recommendations") or [])
    return rows


def build_subscriber_intelligence(
    workspace_id: str | None = None,
    subscriber_profiles: Sequence[Mapping[str, Any]] | None = None,
    optimizer_report: Mapping[str, Any] | None = None,
    market_rows: Sequence[Mapping[str, Any]] | None = None,
    *,
    ledger_report: Mapping[str, Any] | None = None,
    tickets=(), joints=(),
) -> dict[str, Any]:
    profiles = [normalize_profile(profile, index) for index, profile in enumerate(subscriber_profiles or [])]
    checks = validate_profiles(profiles)
    workspace = _text(workspace_id) or "default"
    valid = True
    if optimizer_report:
        digest = optimizer.stable_hash("market_optimizer_hash", {
            key: value for key, value in optimizer_report.items()
            if key not in {"generated_at_utc", "optimizer_hash"}
        }, 32)
        valid = (
            not market_rows and optimizer_report.get("workspace_id") == workspace
            and optimizer_report.get("schema_version") == optimizer.SCHEMA_VERSION
            and optimizer_report.get("preview_only") is True
            and optimizer_report.get("optimizer_hash") == digest
            and isinstance(optimizer_report.get("market_hunter_rows"), list)
            and all(isinstance(row, Mapping) for row in optimizer_report["market_hunter_rows"])
        )
        checks.append(check_row("optimizer_source", "Optimizer workspace, schema and digest", PASS if valid else FAIL))
    raw = market_rows or (optimizer_report or {}).get("market_hunter_rows") or []
    if valid and (not _in_workspace(raw, workspace) or not _in_workspace(subscriber_profiles or [], workspace)):
        valid = False
        checks.append(check_row("workspace_id", "Source workspace mismatch", FAIL))
    # Avoid silently truncating or allocating unbounded subscriber-by-market reports.
    enabled = [profile for profile in profiles if profile["enabled"]]
    if valid and len(enabled) * len(raw) > 50000:
        valid = False
        checks.append(check_row("preview_size", "Maximum 50,000 personalized rows per preview", FAIL))
    try:
        history = index_ledger(workspace, ledger_report)
    except (TypeError, ValueError, KeyError, RecursionError, AttributeError):
        valid = False
        checks.append(check_row("ledger_source", "Check ledger workspace, status and checksum", FAIL))
    markets = market_rows_from_report(optimizer_report, market_rows) if valid and enabled else []
    reports = []
    if markets and not any(check["status"] == FAIL for check in checks):
        reports = [_personalize_scored(profile, markets, history[profile["subscriber_id"].casefold()],
                                       tickets=tickets, joints=joints)
                   for profile in enabled]

    checks.append(check_row("market_rows_present", "Global market rows supplied", PASS if markets else FAIL, details=f"rows={len(markets)}"))
    checks.append(check_row("subscriber_specific_reports", "Subscriber-specific reports generated", PASS if reports else FAIL, details=f"reports={len(reports)}"))
    summary = summarize_checks(checks)
    flat = flatten_reports(reports)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": _now(),
        "workspace_id": _text(workspace_id) or "default",
        "mode": PREVIEW_ONLY,
        **summary,
        "subscriber_count": len(profiles),
        "enabled_subscriber_count": sum(1 for profile in profiles if profile.get("enabled")),
        "market_row_count": len(markets),
        "exposure_ledger_hash": ledger_report["ledger_hash"] if valid and ledger_report is not None else None,
        "profiles": profiles,
        "subscriber_reports": reports,
        "personalized_rows": flat,
        "admin_summary": admin_summary(profiles, reports),
        "subscriber_checks": checks,
        "plan_limits": PLAN_LIMITS,
        "safety_gates": {
            "billing_charge_execution": FORBIDDEN,
            "api_key_exposure": FORBIDDEN,
            "live_wager_execution": FORBIDDEN,
            "account_access": FORBIDDEN,
            "funds_movement": FORBIDDEN,
            "automatic_proof_change": FORBIDDEN,
            "automatic_model_change": FORBIDDEN,
            "profit_guarantee": FORBIDDEN,
        },
        "preview_only": True,
        "files_written": 0,
        "live_changes": 0,
        "warnings": [row for row in checks if row.get("status") == WARN],
        "errors": [row for row in checks if row.get("status") == FAIL],
    }
    report["subscriber_run_id"] = stable_hash("subscriber_run", {
        "workspace_id": workspace, "profiles": profiles, "rows": flat, "ledger": report["exposure_ledger_hash"],
    }, 24)
    report["subscriber_hash"] = stable_hash("subscriber_hash", {key: value for key, value in report.items() if key != "generated_at_utc"}, 32)
    return report


def build_subscriber_intelligence_from_text(
    workspace_id: str | None = None,
    profiles_csv_text: str | None = None,
    optimizer_json_text: str | None = None,
    market_csv_text: str | None = None,
    *,
    ledger_report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        profiles = parse_csv_text(profiles_csv_text)
        markets = parse_csv_text(market_csv_text)
    except ValueError:
        return build_subscriber_intelligence(workspace_id, optimizer_report={"parse_error": "invalid_csv"})
    return build_subscriber_intelligence(workspace_id, profiles, parse_json_object(optimizer_json_text), markets,
                                         ledger_report=ledger_report)


def export_subscriber_intelligence_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report), sort_keys=True, indent=2)


def export_profiles_csv(report: Mapping[str, Any]) -> str:
    rows = report.get("profiles") or []
    if report.get("workspace_id"):
        rows = [dict(row, workspace_id=report["workspace_id"]) for row in rows]
    return csv_from_rows(rows)


def export_personalized_rows_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("personalized_rows") or [])


def export_subscriber_reports_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report.get("subscriber_reports") or []), sort_keys=True, indent=2)


def export_admin_summary_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report.get("admin_summary") or {}), sort_keys=True, indent=2)


def export_subscriber_checks_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("subscriber_checks") or [])


def export_subscriber_manifest_json(report: Mapping[str, Any]) -> str:
    manifest = {key: report.get(key) for key in ("schema_version", "workspace_id", "subscriber_run_id", "subscriber_hash", "generated_at_utc", "subscriber_status", "subscriber_count", "enabled_subscriber_count", "market_row_count", "exposure_ledger_hash", "preview_only", "files_written", "live_changes")}
    return json.dumps(_safe(manifest), sort_keys=True, indent=2)
