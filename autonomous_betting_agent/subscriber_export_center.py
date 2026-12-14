from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from autonomous_betting_agent.row_normalizer import safe_text
from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent.security import redact_secret_text
from autonomous_betting_agent.subscriber_intelligence import csv_from_rows, parse_csv_text, stable_hash
from autonomous_betting_agent import subscriber_ledger as ledger_service
from autonomous_betting_agent.subscriber_exposure import validate_export_limits
from autonomous_betting_agent.subscriber_report import current_picks, render_html, risk_label, selection_label

SCHEMA_VERSION = "subscriber_export_center_v1"
PREVIEW_ONLY = "PREVIEW ONLY"
FORBIDDEN = "FORBIDDEN"
READY = "EXPORT CENTER READY"
REVIEW = "REVIEW REQUIRED"
BLOCKED = "BLOCKED"
PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"

EXPORT_TYPES = (
    "subscriber_report_txt",
    "subscriber_report_html",
    "subscriber_report_csv",
    "subscriber_ledger_csv",
    "admin_audit_json",
)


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


def parse_json_object(json_text: str | None) -> dict[str, Any]:
    text = _text(json_text)
    if not text:
        return {}
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return {"parse_error": "invalid_json"}
    return value if isinstance(value, dict) else {"parse_error": "json_root_not_object"}


def check_row(check_id: str, title: str, status: str, details: str = "", expected: Any = "", actual: Any = "") -> dict[str, Any]:
    return {"check_id": check_id, "title": title, "status": status, "details": details, "expected": expected, "actual": actual}


def subscriber_key(row: Mapping[str, Any]) -> str:
    key = row.get("subscriber_id")
    if not isinstance(key, str) or key.lower().strip() in {"global", "unknown_subscriber"}:
        return ""
    return _text(key)


def _enabled(record: Mapping[str, Any]) -> bool:
    return _text(record.get("enabled", True)).lower() in {"true", "1", "yes", "enabled"}


def _index(records: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    index = {}
    seen = set()
    for row in records:
        sid = subscriber_key(row)
        if not sid or sid.casefold() in seen:
            raise ValueError("Missing or duplicate subscriber ID")
        seen.add(sid.casefold())
        index[sid] = row
    return index


def _public_fields(row: Mapping[str, Any], fields: Sequence[str]) -> dict[str, Any]:
    # Restrict the values as well as the keys. A nested object is never a label.
    output = {}
    for key in fields:
        value = row.get(key)
        if isinstance(value, str):
            output[key] = redact_secret_text(" ".join(value.split()))
        elif isinstance(value, (int, float)) and math.isfinite(value):
            output[key] = value
        elif key in row:
            output[key] = None
    return output


def safe_client_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return _public_fields(row, (
        "subscriber_id", "subscriber_name", "event", "event_id", "event_start_utc",
        "sport", "sportsbook", "market_type", "selection", "player", "prop_name", "team",
        "line", "decimal_odds", "verification_method",
        "minimum_playable_odds", "price_timestamp", "expires_at_utc", "model_probability",
        "calibrated_probability", "implied_probability", "confidence", "ev", "edge",
        "risk_label", "risk_score", "personal_action", "filter_reason", "recommended_stake",
        "why", "why_not", "recommendation_id",
    ))


LEDGER_FIELDS = (
    "subscriber_id", "date", "sport", "league", "event_id", "event", "market_type",
    "selection", "line", "team", "player", "prop_name", "sportsbook", "odds_taken",
    "stake", "result", "profit_loss",
    "profit_basis", "fees_units", "ledger_id", "source_recommendation_id",
)


def build_export_package(
    profile: Mapping[str, Any],
    report: Mapping[str, Any] | None,
    ledger_summary: Mapping[str, Any] | None,
    ledger_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sid = subscriber_key(profile)
    if not sid or not _enabled(profile) or (report is not None and not _enabled(report)):
        raise ValueError("An active subscriber is required")
    recs = (report or {}).get("recommendations", [])
    related = [record for record in (report, ledger_summary) if record is not None]
    if any(subscriber_key(r) != sid for r in [*related, *recs, *ledger_rows]):
        raise ValueError("Subscriber records do not match")

    # Imported counts and labels can be stale even when the original report
    # digest matches. Revalidate before stripping evidence from the client copy.
    name = _public_fields(profile, ("name",)).get("name") or sid
    client_rows = []
    rejected = 0
    for row in recs:
        client = safe_client_row(row)
        client.update(subscriber_id=sid, subscriber_name=name)
        action = client.get("personal_action")
        if action == signals.BET:
            reason = signals.validate_subscriber_pick(profile, row)
            if reason:
                rejected += 1
                client.update(personal_action=signals.NO_BET, filter_reason=reason, why="", why_not=reason)
        elif action not in (signals.WAIT, signals.WATCH, signals.NO_BET):
            client["personal_action"] = signals.NO_BET
        if client["personal_action"] != signals.BET:
            client["recommended_stake"] = 0.0
        client_rows.append(client)
    counts = Counter(row["personal_action"] for row in client_rows)
    actions = [row for row in client_rows if row["personal_action"] == signals.BET]
    if len({r["event_id"].casefold() for r in actions}) != len(actions):
        raise ValueError("Multiple active selections for the same event")
    if actions and len(actions) > int(profile["max_daily_bets"]):
        raise ValueError("Daily limit exceeded")

    totals = ledger_service.subscriber_summary(sid, ledger_rows) if ledger_rows else {}
    has_ledger = bool(ledger_summary and ledger_rows)
    package = {
        "subscriber_id": sid,
        "subscriber_name": name,
        "enabled": True,
        "partner": _text(profile.get("partner") or "direct"),
        "plan": _text(profile.get("plan") or "starter"),
        "risk_level": _text(profile.get("risk_level") or "balanced"),
        "has_report": bool(report),
        "has_ledger": has_ledger,
        "recommendation_count": len(client_rows),
        "rejected_count": rejected,
        "bet_count": len(actions),
        "watch_count": counts[signals.WATCH],
        "wait_count": counts[signals.WAIT],
        "no_bet_count": counts[signals.NO_BET],
        "ledger_row_count": len(ledger_rows),
        "unique_event_count": totals.get("unique_event_count", 0),
        "win_rate_ex_push_cancel": totals.get("win_rate_ex_push_cancel"),
        "roi": totals.get("roi"),
        "roi_basis": totals.get("roi_basis", "unavailable"),
        "profit_loss": totals.get("profit_loss"),
        "stake": totals.get("stake"),
        "client_safe_rows": client_rows,
        "ledger_rows": [_public_fields(row, LEDGER_FIELDS) for row in ledger_rows],
        "allowed_exports": list(EXPORT_TYPES),
        "package_status": "READY" if report and has_ledger and not rejected else REVIEW,
    }
    package["subscriber_report_hash"] = (report or {}).get("report_hash") or stable_hash("empty_report", {"subscriber_id": sid}, 12)
    package["ledger_summary_hash"] = stable_hash("ledger_summary", totals, 16)
    package["package_id"] = stable_hash("subscriber_package", package, 18)
    return package


def build_export_packages(
    profiles: Sequence[Mapping[str, Any]],
    subscriber_reports: Sequence[Mapping[str, Any]],
    ledger_summaries: Sequence[Mapping[str, Any]],
    ledger_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    reports = _index(subscriber_reports)
    summaries = _index(ledger_summaries)
    rows_by_id = defaultdict(list)
    for row in ledger_rows:
        if not subscriber_key(row):
            raise ValueError("Unassigned ledger row")
        rows_by_id[subscriber_key(row)].append(row)
    # Never infer an active recipient from ledger history or a fallback name.
    return [
        build_export_package(profile, reports[sid], summaries.get(sid), rows_by_id[sid])
        for sid, profile in sorted(_index(profiles).items())
        if _enabled(profile) and sid in reports and _enabled(reports[sid])
    ]


def _total(packages: Sequence[Mapping[str, Any]], key: str) -> float | None:
    amounts = [package.get(key) for package in packages if package["has_ledger"]]
    if not amounts or None in amounts or len(amounts) != len(packages):
        return None
    try:
        total = math.fsum(amounts)
    except OverflowError:
        return None
    return total if math.isfinite(total) else None


def package_index_rows(packages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for package in packages or []:
        rows.append({
            "package_id": package.get("package_id"),
            "subscriber_id": package.get("subscriber_id"),
            "subscriber_name": package.get("subscriber_name"),
            "partner": package.get("partner"),
            "plan": package.get("plan"),
            "risk_level": package.get("risk_level"),
            "package_status": package.get("package_status"),
            "has_report": package.get("has_report"),
            "has_ledger": package.get("has_ledger"),
            "recommendation_count": package.get("recommendation_count"),
            "bet_count": package.get("bet_count"),
            "no_bet_count": package.get("no_bet_count"),
            "ledger_row_count": package.get("ledger_row_count"),
            "unique_event_count": package.get("unique_event_count"),
            "win_rate_ex_push_cancel": package.get("win_rate_ex_push_cancel"),
            "roi": package.get("roi"),
            "roi_basis": package.get("roi_basis"),
            "profit_loss": package.get("profit_loss"),
            "allowed_exports": ",".join(package.get("allowed_exports") or []),
        })
    return rows


def partner_summary(packages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for package in packages or []:
        groups[_text(package.get("partner")) or "unknown"].append(package)
    rows = []
    for partner, group in sorted(groups.items()):
        rows.append({
            "partner": partner,
            "subscriber_count": len(group),
            "ready_packages": sum(1 for row in group if row.get("package_status") == "READY"),
            "bet_count": sum(int(row.get("bet_count") or 0) for row in group),
            "no_bet_count": sum(int(row.get("no_bet_count") or 0) for row in group),
            "profit_loss": _total(group, "profit_loss"),
            "stake": _total(group, "stake"),
        })
    return rows


def distribution_rows(packages: Sequence[Mapping[str, Any]], field: str) -> list[dict[str, Any]]:
    counts = Counter(_text(package.get(field)) or "unknown" for package in packages or [])
    return [{field: key, "subscriber_count": value} for key, value in sorted(counts.items())]


def admin_dashboard_summary(packages: Sequence[Mapping[str, Any]], intelligence_report: Mapping[str, Any], ledger_report: Mapping[str, Any]) -> dict[str, Any]:
    total_stake = _total(packages, "stake")
    total_pnl = _total(packages, "profit_loss")
    portfolio_roi = total_pnl / total_stake if total_pnl is not None and total_stake and total_stake > 0 else None
    return {
        "subscriber_count": len(packages),
        "ready_package_count": sum(1 for package in packages if package.get("package_status") == "READY"),
        "review_required_count": sum(1 for package in packages if package.get("package_status") != "READY"),
        "total_recommendation_rows": sum(int(package.get("recommendation_count") or 0) for package in packages),
        "total_bet_count": sum(int(package.get("bet_count") or 0) for package in packages),
        "total_no_bet_count": sum(int(package.get("no_bet_count") or 0) for package in packages),
        "total_ledger_rows": sum(int(package.get("ledger_row_count") or 0) for package in packages),
        "total_unique_events": len({
            row["event_id"].casefold() for package in packages for row in package["ledger_rows"] if row.get("event_id")
        }),
        "total_profit_loss": total_pnl,
        "total_stake": total_stake,
        "portfolio_roi": portfolio_roi if portfolio_roi is not None and math.isfinite(portfolio_roi) else None,
        "roi_bases": sorted({package["roi_basis"] for package in packages}),
        "source_subscriber_hash": intelligence_report.get("subscriber_hash"),
        "source_ledger_hash": ledger_report.get("ledger_hash"),
    }


def _source_valid(report: Mapping[str, Any], workspace: str, *, ledger: bool = False) -> bool:
    """Detect mismatched snapshots and edits, without assuming a signature."""
    key = "ledger_hash" if ledger else "subscriber_hash"
    prefix = "subscriber_ledger_hash" if ledger else key
    status = report.get("ledger_status" if ledger else "subscriber_status")
    if (
        report.get("workspace_id") != workspace
        or report.get("preview_only") is not True
        or report.get("live_changes") != 0
        or report.get("fail_count") != 0
        or status not in (ledger_service.READY if ledger else signals.READY, REVIEW)
        or report.get("schema_version") != (ledger_service.SCHEMA_VERSION if ledger else signals.SCHEMA_VERSION)
    ):
        return False
    payload = {k: v for k, v in report.items() if k not in (key, "generated_at_utc")}
    try:
        return report.get(key) == stable_hash(prefix, payload, 32)
    except (RecursionError, ValueError):
        return False


def _scoped_packages(workspace, intelligence, ledger, profile_rows, current_profiles, current_ledger, include_history):
    profiles = _index(intelligence["profiles"])
    if (any(signals.normalize_profile(p) != p for p in profiles.values())
            or any(check["status"] == FAIL for check in signals.validate_profiles(list(profiles.values())))):
        raise ValueError("Rebuild the preview with valid subscriber profiles")
    # History visibility only controls output. It must never disable limits.
    validate_export_limits(intelligence, ledger, current_ledger)
    reports = intelligence["subscriber_reports"]
    summaries = ledger.get("subscriber_summaries", [])
    ledger_rows = ledger.get("ledger_rows", [])
    filters = _index(profile_rows) if profile_rows is not None else None
    saved = _index(current_profiles) if current_profiles is not None else None
    for records in (profiles.values(), reports, summaries, ledger_rows, profile_rows or []):
        if any(row.get("workspace_id", workspace) != workspace for row in records):
            raise ValueError("Workspace mismatch")
    for report in reports:
        if any(row.get("workspace_id", workspace) != workspace for row in report["recommendations"]):
            raise ValueError("Workspace mismatch")
    # Manual CSV can narrow the recipient list, never expand it or change risk.
    selected = []
    for sid, profile in profiles.items():
        if profile.get("enabled") is not True:
            continue
        if filters is not None and (sid not in filters or not _enabled(filters[sid])):
            continue
        if saved is not None:
            if sid not in saved or not _enabled(saved[sid]):
                continue
            if saved[sid] != profile:
                raise ValueError("Rebuild the preview after profile edits")
        selected.append(profile)
    if not include_history:
        return build_export_packages(selected, reports, [], [])
    return build_export_packages(selected, reports, summaries, ledger_rows)


def validate_export_center(intelligence_report, ledger_report, packages):
    missing = [p["subscriber_id"] for p in packages if not p["has_ledger"]]
    rejected = sum(p["rejected_count"] for p in packages)
    return [
        check_row("export_packages_created", "Matching enabled recipients", PASS if packages else FAIL),
        check_row("missing_ledgers", "Each subscriber has a ledger", WARN if missing else PASS, actual=missing),
        check_row("current_quotes", "Expired or unsupported recommendations removed", WARN if rejected else PASS, actual=rejected),
        check_row("source_review", "Source review", WARN if REVIEW in (
            intelligence_report.get("subscriber_status"), ledger_report.get("ledger_status")
        ) else PASS),
    ]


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
    return {"export_status": status, "pass_count": pass_count, "warn_count": warn_count, "fail_count": fail_count}


def build_subscriber_export_center(
    workspace_id: str | None = None,
    intelligence_report: Mapping[str, Any] | None = None,
    ledger_report: Mapping[str, Any] | None = None,
    profile_rows: Sequence[Mapping[str, Any]] | None = None,
    *,
    current_profiles: Sequence[Mapping[str, Any]] | None = None,
    current_ledger: Mapping[str, Any] | None = None,
    include_history: bool = True,
) -> dict[str, Any]:
    intelligence = intelligence_report or {}
    ledger = ledger_report or {}
    workspace = _text(workspace_id) or _text(intelligence.get("workspace_id")) or "default"
    valid_intelligence = _source_valid(intelligence, workspace)
    valid_ledger = not ledger or _source_valid(ledger, workspace, ledger=True)
    checks = [
        check_row("intelligence_report", "Current workspace intelligence snapshot", PASS if valid_intelligence else FAIL),
        check_row("ledger_report", "Current workspace ledger snapshot", PASS if valid_ledger else FAIL),
    ]
    packages = []
    if valid_intelligence and valid_ledger:
        try:
            packages = _scoped_packages(
                workspace, intelligence, ledger, profile_rows, current_profiles, current_ledger, include_history
            )
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            checks.append(check_row("records", "Check subscriber IDs, workspace and profile settings", FAIL))
    if not include_history:
        ledger = {}
    checks.extend(validate_export_center(intelligence, ledger, packages))
    index_rows = package_index_rows(packages)
    summary = summarize_checks(checks)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": _now(),
        "workspace_id": workspace,
        "mode": PREVIEW_ONLY,
        **summary,
        "admin_dashboard_summary": admin_dashboard_summary(packages, intelligence if packages else {}, ledger if packages else {}),
        "package_count": len(packages),
        "export_packages": packages,
        "package_index_rows": index_rows,
        "partner_summary_rows": partner_summary(packages),
        "plan_distribution_rows": distribution_rows(packages, "plan"),
        "risk_distribution_rows": distribution_rows(packages, "risk_level"),
        "export_checks": checks,
        "allowed_export_types": list(EXPORT_TYPES),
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
    report["export_run_id"] = stable_hash("subscriber_export", {"workspace_id": report["workspace_id"], "packages": index_rows}, 24)
    report["export_hash"] = stable_hash("subscriber_export_hash", {key: value for key, value in report.items() if key != "generated_at_utc"}, 32)
    return report


def build_subscriber_export_center_from_text(
    workspace_id: str | None = None,
    intelligence_json_text: str | None = None,
    ledger_json_text: str | None = None,
    profiles_csv_text: str | None = None,
    *,
    current_profiles: Sequence[Mapping[str, Any]] | None = None,
    current_ledger: Mapping[str, Any] | None = None,
    include_history: bool = True,
) -> dict[str, Any]:
    try:
        filters = parse_csv_text(profiles_csv_text) if (profiles_csv_text or "").strip() else None
    except ValueError:
        filters = []
    ledger = parse_json_object(ledger_json_text)
    if ledger_json_text and ledger_json_text.strip() and not ledger:
        ledger = {"parse_error": "empty_ledger"}
    return build_subscriber_export_center(
        workspace_id, parse_json_object(intelligence_json_text), ledger, filters,
        current_profiles=current_profiles, current_ledger=current_ledger, include_history=include_history,
    )


def export_subscriber_export_center_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report), sort_keys=True, indent=2)


def export_package_index_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("package_index_rows") or [])


def export_partner_summary_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("partner_summary_rows") or [])


def export_plan_distribution_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("plan_distribution_rows") or [])


def export_risk_distribution_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("risk_distribution_rows") or [])


def export_client_safe_rows_csv(report: Mapping[str, Any]) -> str:
    rows = []
    for package in report.get("export_packages") or []:
        for row in package.get("client_safe_rows") or []:
            rows.append({"package_id": package.get("package_id"), **dict(row)})
    return csv_from_rows(rows)


def export_admin_dashboard_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report.get("admin_dashboard_summary") or {}), sort_keys=True, indent=2)


def export_export_checks_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("export_checks") or [])


def export_export_manifest_json(report: Mapping[str, Any]) -> str:
    manifest = {key: report.get(key) for key in ("schema_version", "workspace_id", "export_run_id", "export_hash", "generated_at_utc", "export_status", "package_count", "preview_only", "files_written", "live_changes")}
    return json.dumps(_safe(manifest), sort_keys=True, indent=2)


def subscriber_package(report: Mapping[str, Any], subscriber_id: str) -> Mapping[str, Any]:
    """Select exactly one active recipient, including on a download rerun."""
    selected = [p for p in report["export_packages"] if p["subscriber_id"] == subscriber_id]
    if report["export_status"] not in (READY, REVIEW) or len(selected) != 1 or selected[0]["enabled"] is not True:
        raise ValueError("No active package for that subscriber")
    package = selected[0]
    if any(subscriber_key(row) != subscriber_id for row in (*package["client_safe_rows"], *package["ledger_rows"])):
        raise ValueError("Mismatched recipient")
    payload = {k: v for k, v in package.items() if k != "package_id"}
    if package.get("package_id") != stable_hash("subscriber_package", payload, 18):
        raise ValueError("Recipient package changed")
    return package


def export_subscriber_html(report: Mapping[str, Any], subscriber_id: str, lang: str = "en") -> str:
    """Portable, printable report with no administrative or ledger records."""
    package = subscriber_package(report, subscriber_id)
    return render_html(package["subscriber_name"], subscriber_id, report["generated_at_utc"],
                       package["client_safe_rows"], lang == "es")


def export_subscriber_text(report: Mapping[str, Any], subscriber_id: str, lang: str = "en") -> str:
    """Plain text for phones and messaging, with no admin or ledger fields."""
    package = subscriber_package(report, subscriber_id)
    es = lang == "es"
    lines = [
        "ABA Signal Pro  ·  " + ("Vista previa" if es else "Preview"),
        f'{package["subscriber_name"]}  ({subscriber_id})',
        report["generated_at_utc"],
        "",
    ]
    picks = current_picks(package["client_safe_rows"])
    if not picks:
        lines.append("SIN APUESTA · Ninguna selección cumple todos los criterios actuales."
                     if es else "NO BET · No selection meets all current criteria.")
    for i, row in enumerate(picks, 1):
        contract = selection_label(row, es)
        price, minimum = row["decimal_odds"], row["minimum_playable_odds"]
        model = row.get("calibrated_probability") or row["model_probability"]
        implied, value, stake = row["implied_probability"], row["ev"], row["recommended_stake"]
        risk = risk_label(row, es)
        lines.extend([
            f'{i}. {row["event"]}  ·  {row["event_start_utc"]}',
            contract,
            f'{row["sportsbook"]}  ·  {price}  ·  ' + ("Mínimo " if es else "Minimum ") + str(minimum),
            (f"Probabilidad estimada {model:.1%} frente a {implied:.1%} implícita"
             if es else f"Estimated probability {model:.1%} vs. {implied:.1%} implied"),
            (f"Valor esperado {value:+.1%}  ·  Riesgo {risk}  ·  Monto sugerido {stake:g}"
             if es else f"Expected value {value:+.1%}  ·  Risk {risk}  ·  Suggested stake {stake:g}"),
            ("Precio observado " if es else "Price observed ") + str(row["price_timestamp"]),
            ("Vence " if es else "Expires ") + str(row["expires_at_utc"]),
            "",
        ])
    lines.extend([
        ("Si cambia la cuota o vence el precio, vuelve a evaluar la selección."
         if es else "Recheck the selection if the price changes or expires."),
        ("Análisis informativo. Sin apuestas automáticas ni ganancias garantizadas."
         if es else "Research preview. No automatic wagering or guaranteed returns."),
    ])
    return "\n".join(lines)
