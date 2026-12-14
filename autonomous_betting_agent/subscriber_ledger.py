from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from autonomous_betting_agent.commercial_platform_tools import normalize_workspace_id
from autonomous_betting_agent.market_optimizer_preview import safe_float as _parse_float
from autonomous_betting_agent.market_quote import number
from autonomous_betting_agent.report_accounting import (
    FEE_FIELDS, GRADE_FIELDS, INPUT_FIELD, NET_FIELDS, PRICE_FIELDS, STAKE_FIELDS, accounting_result,
)
from autonomous_betting_agent.row_normalizer import clean_key, safe_text
from autonomous_betting_agent.security import FORMULA_PREFIXES, MAX_CSV_COLUMNS, MAX_CSV_ROWS

SCHEMA_VERSION = "subscriber_ledger_v1"
PREVIEW_ONLY = "PREVIEW ONLY"
FORBIDDEN = "FORBIDDEN"
READY = "LEDGER REPORTS READY"
REVIEW = "REVIEW REQUIRED"
BLOCKED = "BLOCKED"
PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"

RESULT_WIN = "win"
RESULT_LOSS = "loss"
RESULT_PUSH = "push"
RESULT_CANCEL = "cancel"
RESULT_PENDING = "pending"
RESULT_UNKNOWN = "unknown"
SETTLED_RESULTS = {RESULT_WIN, RESULT_LOSS, RESULT_PUSH, RESULT_CANCEL}
WORKSPACE_FIELDS = ("workspace_id", "test_window_id", "aba_test_window_id", "workspace")
EVENT_IDS = ("event_id", "manual_event_id", "provider_event_id", "game_id", "match_id",
             "verified_event_id", "matched_event_id", "quote_event_id")
DECIMAL_FIELDS = ("odds_taken", *PRICE_FIELDS, "odds")
AMERICAN_FIELDS = ("american_odds", "odds_american", "american_price")
ESCAPED_PREFIXES = ("'", *FORMULA_PREFIXES)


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
    text = _text(csv_text)
    if not text:
        return []
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    headers = [clean_key(_text(key)) for key in reader.fieldnames or []]
    if len(headers) > MAX_CSV_COLUMNS or not all(headers) or len(headers) != len(set(headers)):
        raise ValueError("Missing or duplicate ledger column")
    reader.fieldnames = headers
    rows = []
    for row in reader:
        if len(rows) >= MAX_CSV_ROWS or None in row or None in row.values():
            raise ValueError("Row width differs from header")
        marker = row.pop("aba_csv_escaping", "").strip()
        if marker and marker != "apostrophe_v1":
            raise ValueError("Unknown ledger CSV escaping")
        if marker:
            # External CSVs may contain literal leading apostrophes. Undo our own
            # encoding only on marked rows, including doubled literal apostrophes.
            for key, value in row.items():
                if value.startswith("'") and value[1:].startswith(ESCAPED_PREFIXES):
                    row[key] = value[1:]
        # Keep explicit invalid amounts such as NaN distinct from blank cells.
        rows.append({key: value.strip() for key, value in row.items()})
    return rows


def parse_json_object(json_text: str | None) -> dict[str, Any]:
    text = _text(json_text)
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {"parse_error": "invalid_json"}
    return value if isinstance(value, dict) else {"parse_error": "json_root_not_object"}


def csv_from_rows(rows: Sequence[Mapping[str, Any]]) -> str:
    row_list = [dict(row) for row in rows or []]
    fieldnames: list[str] = []
    for row in row_list:
        escaped = False
        for key, value in row.items():
            if str(key) not in fieldnames:
                fieldnames.append(str(key))
            if isinstance(value, str) and value.startswith(ESCAPED_PREFIXES):
                escaped = True
                row[key] = "'" + value
        if escaped:
            row["aba_csv_escaping"] = "apostrophe_v1"
            if "aba_csv_escaping" not in fieldnames:
                fieldnames.append("aba_csv_escaping")
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    if fieldnames:
        writer.writeheader()
        writer.writerows(row_list)
    return output.getvalue()


def results_worksheet(preview: Mapping[str, Any], workspace_id: str, selected_id: str) -> str:
    """Prepare an ungraded tracking sheet, without implying an observed transaction."""
    from autonomous_betting_agent import subscriber_intelligence as signals

    if (preview.get("workspace_id") != workspace_id or preview.get("subscriber_status") != signals.READY
            or preview.get("preview_only") is not True):
        return ""
    payload = {k: v for k, v in preview.items() if k not in {"generated_at_utc", "subscriber_hash"}}
    if preview.get("subscriber_hash") != signals.stable_hash("subscriber_hash", payload, 32):
        return ""
    profile = next((p for p in preview["profiles"] if p["subscriber_id"] == selected_id and p["enabled"]), None)
    if not profile:
        return ""
    rows = []
    for row in preview["personalized_rows"]:
        if row["subscriber_id"] != selected_id or row["personal_action"] != signals.BET:
            continue
        if signals.validate_subscriber_pick(profile, row):
            continue
        rows.append({
            "workspace_id": workspace_id, "subscriber_id": selected_id, "ledger_id": row["recommendation_id"],
            "date": row["event_start_utc"], "event_id": row["event_id"], "event": row["event"],
            "sport": row["sport"], "market_type": row["market_type"], "selection": row["selection"],
            "line": safe_float(row["line"]), "team": row["team"], "player": row["player"], "prop_name": row["prop_name"],
            "sportsbook": "", "odds_taken": "", "stake": "", "result": RESULT_PENDING, "profit_loss": "",
            "fees_units": "", "source_recommendation_id": row["recommendation_id"],
        })
    return csv_from_rows(rows)


def safe_float(value: Any) -> float | None:
    try:
        number = _parse_float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if number is not None and math.isfinite(number) else None


def _first(row: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = _text(row.get(key))
        if value:
            return value
    return ""


def _present(value: Any) -> bool:
    return value is not None and bool(str(value).strip())


def _amount(row: Mapping[str, Any], fields: tuple[str, ...]) -> float | str | None:
    """Resolve aliases without silently treating percentages or decimal commas as units."""
    amounts = set()
    for field in fields:
        value = row.get(field)
        if not _present(value):
            continue
        raw = str(value).strip()
        parsed = number(raw)
        if parsed is None or "_" in raw:
            return "invalid"
        amounts.add(parsed)
    if len(amounts) > 1:
        return "conflicting"
    return amounts.pop() if amounts else None


def _settlement(row: Mapping[str, Any]) -> dict[str, Any]:
    """Adapt only visible receipt fields to Report Studio's settlement contract."""
    legacy_labels = {"-1": "loss", "-1.0": "loss", "unsettled": "pending", "no action": "cancel"}
    source = {key: legacy_labels.get(_text(row[key]).lower(), row[key]) for key in GRADE_FIELDS if key in row}
    # A derived CSV amount is a cross-check, never a replacement net receipt.
    derived = row.get("profit_basis") in ("derived_after_explicit_fees", "derived_before_unspecified_fees")
    net_fields = tuple(k for k in (*NET_FIELDS, "unit_profit") if not derived or k != "profit_loss")
    price = decimal_odds(row)
    source.update(stake_units=_amount(row, (*STAKE_FIELDS, "stake", "amount")),
                  profit_units=_amount(row, net_fields), fees_units=_amount(row, FEE_FIELDS),
                  odds_at_pick=price)
    receipt = accounting_result(source)
    issues = []
    if price is None and any(_present(row.get(k)) for k in (*DECIMAL_FIELDS, *AMERICAN_FIELDS)):
        issues.append("invalid_or_conflicting_odds")
    if derived:
        expected = _amount(row, ("profit_loss",))
        if (source["profit_units"] is not None or
                (expected is not None and (expected != receipt["profit_units"]
                                            or receipt["report_profit_basis"] != row["profit_basis"]))):
            issues.append("derived_profit_mismatch")
    elif receipt["result_status"] == "PENDING" and source["profit_units"] not in (None, 0):
        issues.append("unsettled_net_profit")
    # The reporting engine normally honors a cached input snapshot. A worksheet
    # can be edited afterwards, so an embedded copy must never override the cells.
    if _present(row.get(INPUT_FIELD)):
        try:
            snapshot = json.loads(row[INPUT_FIELD])
            if not isinstance(snapshot, dict) or INPUT_FIELD in snapshot:
                raise ValueError
            previous = accounting_result(snapshot)
            if any(previous[k] != receipt[k] for k in ("result_status", "profit_units", "report_stake_units",
                                                        "report_profit_basis", "report_accounting_quarantined")):
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            issues.append("inconsistent_accounting_snapshot")
    if issues:
        receipt.update(profit_units=None, report_profit_basis="unavailable", report_accounting_quarantined=True,
                       report_accounting_issues="; ".join(filter(None, [receipt["report_accounting_issues"], *issues])))
    return receipt


def result_status(value: Any) -> str:
    grade = _settlement({"result": value})["result_status"]
    return RESULT_CANCEL if grade == "CANCELLED" else grade.lower()


def event_key(row: Mapping[str, Any]) -> str:
    key = _first(row, *EVENT_IDS, "event_key")
    if key.casefold() in {"unknown", "-", "no pick", "unavailable"}:
        return ""
    # Recognize a synthetic ID from a previous worksheet, without guessing
    # that every provider ID starting with "event_" was generated locally.
    if key.startswith("event_"):
        event = _first(row, "event", "matchup", "game", "event_name")
        date = _first(row, "event_start_utc", "event_date", "start_time", "date")
        identity = {"event": event.casefold(), "date": date, "sport": _text(row.get("sport")).lower()}
        if event and date and key == stable_hash("event", identity, 16):
            return ""
    return key


def subscriber_id(row: Mapping[str, Any]) -> str:
    # A name in a proof row can refer to a player, not the recipient.
    ids = {_text(row.get(key)) for key in ("subscriber_id", "client_id", "subscriber")}
    ids.discard("")
    return ids.pop() if len(ids) == 1 else ""


def matches_workspace(row: Mapping[str, Any], workspace_id: str, *, require_id: bool = False) -> bool:
    labels = [_text(row.get(key)) for key in WORKSPACE_FIELDS if _text(row.get(key))]
    return (bool(labels) or not require_id) and all(v.lower() == workspace_id for v in labels)


def decimal_odds(row: Mapping[str, Any]) -> float | None:
    decimal = _amount(row, DECIMAL_FIELDS)
    american = _amount(row, AMERICAN_FIELDS)
    if isinstance(decimal, str) or isinstance(american, str):
        return None
    if american is not None:
        if abs(american) < 100:
            return None
        converted = 1.0 + (american / 100.0 if american > 0 else 100.0 / abs(american))
        # The optimizer rounds converted American prices to six decimal places.
        if converted <= 1 or (decimal is not None and round(decimal, 6) != round(converted, 6)):
            return None
        if decimal is None:
            decimal = converted
    return decimal if decimal is not None and decimal > 1 else None


def stake(row: Mapping[str, Any]) -> float | None:
    return _settlement(row)["report_stake_units"]


def profit_loss(row: Mapping[str, Any]) -> float | None:
    return _settlement(row)["profit_units"]


def normalize_ledger_row(row: Mapping[str, Any], index: int = 0) -> dict[str, Any]:
    receipt = _settlement(row)
    grade = receipt["result_status"]
    source_id = _first(row, "source_recommendation_id", "recommendation_id", "proof_id", "tracking_id")
    normalized = {
        "ledger_id": _text(row.get("ledger_id")) or stable_hash("ledger", source_id or row, 18),
        "workspace_id": normalize_workspace_id(_first(row, *WORKSPACE_FIELDS)),
        "subscriber_id": subscriber_id(row),
        "subscriber_name": _first(row, "subscriber_name", "name"),
        "date": _first(row, "event_start_utc", "start_time", "event_date", "date"),
        "sport": _text(row.get("sport")).lower(),
        "league": _text(row.get("league")).lower(),
        "event_id": event_key(row),
        "event": _first(row, "event", "matchup", "game", "event_name"),
        "market_type": _first(row, "market_type", "market", "bet_type").lower(),
        "selection": _first(row, "selection", "pick", "prediction", "recommended_bet"),
        "line": safe_float(_first(row, "line", "line_point")),
        "team": _text(row.get("team")),
        "player": _text(row.get("player")),
        "prop_name": _text(row.get("prop_name")),
        "sportsbook": _first(row, "sportsbook", "bookmaker", "book", "casino").lower(),
        "odds_taken": decimal_odds(row),
        "stake": receipt["report_stake_units"],
        "result": RESULT_CANCEL if grade == "CANCELLED" else grade.lower(),
        "profit_loss": receipt["profit_units"],
        "fees_units": safe_float(_first(row, "fees_units", "commission_units")),
        "profit_basis": receipt["report_profit_basis"],
        "accounting_issues": receipt["report_accounting_issues"],
        "accounting_quarantined": receipt["report_accounting_quarantined"],
        "risk_level": _first(row, "risk_level", "risk_label").lower(),
        "ev": safe_float(_first(row, "ev", "computed_ev_decimal", "expected_value_per_unit")),
        "edge": safe_float(_first(row, "edge", "model_edge", "calibrated_edge")),
        "clv": safe_float(_first(row, "clv", "closing_line_value")),
        "source_recommendation_id": source_id,
    }
    normalized["row_hash"] = stable_hash("ledger_row", normalized, 18)
    return normalized


def outcome_counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts = Counter(row.get("result") for row in rows or [])
    return {
        "wins": counts.get(RESULT_WIN, 0),
        "losses": counts.get(RESULT_LOSS, 0),
        "pushes": counts.get(RESULT_PUSH, 0),
        "cancels": counts.get(RESULT_CANCEL, 0),
        "pending": counts.get(RESULT_PENDING, 0),
        "unknown": counts.get(RESULT_UNKNOWN, 0),
    }


def win_rate(rows: Sequence[Mapping[str, Any]]) -> float | None:
    counts = outcome_counts(rows)
    graded = counts["wins"] + counts["losses"]
    if graded <= 0:
        return None
    return round(counts["wins"] / graded, 6)


def _settled_totals(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    settled = [row for row in rows if row.get("result") in SETTLED_RESULTS]
    unavailable = {"profit_loss": None, "stake": None, "roi": None, "roi_basis": "unavailable"}
    if not settled or any(row.get("accounting_quarantined") for row in rows):
        return unavailable

    def total(key: str) -> float | None:
        amounts = [safe_float(row.get(key)) for row in settled]
        if any(value is None or (key == "stake" and value <= 0) for value in amounts):
            return None
        try:
            amount = math.fsum(amounts)
        except OverflowError:
            return None
        return amount if math.isfinite(amount) else None

    amount, net = total("stake"), total("profit_loss")
    ratio = safe_float(net / amount) if amount and net is not None else None
    basis = "unavailable"
    if ratio is not None:
        sources = {row.get("profit_basis") for row in settled}
        if "derived_before_unspecified_fees" in sources:
            basis = "includes_estimates_before_unspecified_fees"
        elif sources == {"explicit_net_profit"}:
            basis = "explicit_net_profit"
        else:
            basis = "reported_or_derived"
    return {"profit_loss": net, "stake": amount, "roi": ratio, "roi_basis": basis}


def roi(rows: Sequence[Mapping[str, Any]]) -> float | None:
    return _settled_totals(rows)["roi"]


def _event_count(rows: Sequence[Mapping[str, Any]]) -> int:
    return len({row["event_id"].casefold() for row in rows if row.get("event_id")})


def group_performance(rows: Sequence[Mapping[str, Any]], field: str) -> list[dict[str, Any]]:
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows or []:
        groups[_text(row.get(field)) or "unknown"].append(row)
    output = []
    for key, group_rows in sorted(groups.items()):
        counts = outcome_counts(group_rows)
        output.append({
            field: key,
            "row_count": len(group_rows),
            "unique_event_count": _event_count(group_rows),
            **counts,
            "win_rate_ex_push_cancel": win_rate(group_rows),
            **_settled_totals(group_rows),
        })
    return sorted(output, key=lambda row: (row["profit_loss"] is not None, row["profit_loss"],
                                           row["roi"] is not None, row["roi"]), reverse=True)


def mistake_patterns(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    patterns = []
    for field in ("sport", "market_type", "sportsbook", "risk_level"):
        for perf in group_performance(rows, field):
            losses = int(perf.get("losses") or 0)
            wins = int(perf.get("wins") or 0)
            roi_value = perf.get("roi")
            if losses >= 2 and losses > wins:
                patterns.append({"pattern_id": f"loss_cluster_{field}_{perf.get(field)}", "field": field, "value": perf.get(field), "severity": "WARN", "reason": "losses exceed wins", "row_count": perf.get("row_count"), "roi": roi_value})
            if roi_value is not None and roi_value < -0.1:
                patterns.append({"pattern_id": f"negative_roi_{field}_{perf.get(field)}", "field": field, "value": perf.get(field), "severity": "WARN", "reason": "segment ROI below -10%", "row_count": perf.get("row_count"), "roi": roi_value})
    return patterns


def subscriber_summary(subscriber: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    settled = [row for row in rows if row.get("result") in SETTLED_RESULTS]
    counts = outcome_counts(rows)

    def ranked(field: str) -> list[dict[str, Any]]:
        return [segment for segment in group_performance(rows, field)
                if segment["profit_loss"] is not None and segment[field] != "unknown"]

    sports, markets, books = ranked("sport"), ranked("market_type"), ranked("sportsbook")
    return {
        "subscriber_id": subscriber,
        "row_count": len(rows),
        "settled_row_count": len(settled),
        "unique_event_count": _event_count(rows),
        **counts,
        "win_rate_ex_push_cancel": win_rate(rows),
        **_settled_totals(rows),
        "best_sport": sports[0]["sport"] if sports else None,
        "worst_sport": sports[-1]["sport"] if sports else None,
        "best_market_type": markets[0]["market_type"] if markets else None,
        "worst_market_type": markets[-1]["market_type"] if markets else None,
        "best_sportsbook": books[0]["sportsbook"] if books else None,
        "worst_sportsbook": books[-1]["sportsbook"] if books else None,
        "mistake_pattern_count": len(mistake_patterns(rows)),
    }


def build_subscriber_ledger_reports(workspace_id: str | None = None, ledger_rows: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    workspace = normalize_workspace_id(workspace_id)
    accepted = []
    rejected = Counter()
    for row in ledger_rows or []:
        if not matches_workspace(row, workspace):
            rejected["workspace_mismatch"] += 1
        elif len({_text(row.get(k)).casefold() for k in EVENT_IDS if _text(row.get(k))}) > 1:
            rejected["conflicting_event_ids"] += 1
        elif subscriber_id(row).casefold() in {"", "global", "unknown_subscriber"}:
            rejected["missing_subscriber_id"] += 1
        else:
            accepted.append(normalize_ledger_row({**row, "workspace_id": workspace}))

    # An identifier is unique within a subscriber, not across the whole workspace.
    identities = Counter((r["subscriber_id"].casefold(), r["ledger_id"]) for r in accepted)
    normalized = []
    for row in accepted:
        if identities[(row["subscriber_id"].casefold(), row["ledger_id"])] > 1:
            rejected["duplicate_ledger_id"] += 1
        else:
            normalized.append(row)
    checks = [check_row(reason, "Excluded input rows", FAIL, actual=count) for reason, count in rejected.items()]
    return _build_report(workspace, normalized, checks)


def select_subscriber_ledger(report: Mapping[str, Any], selected_id: str) -> dict[str, Any]:
    """Rebuild the complete view, including downloads, from just one subscriber's rows."""
    rows = [row for row in report.get("ledger_rows", []) if row["subscriber_id"] == selected_id]
    if report.get("ledger_status") == BLOCKED:
        rows = []
    return _build_report(report["workspace_id"], rows, [])


def _build_report(workspace_id: str, normalized: list[dict[str, Any]], extra_checks: list[dict[str, Any]]) -> dict[str, Any]:

    by_subscriber: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in normalized:
        by_subscriber[row["subscriber_id"]].append(row)
    summaries = [subscriber_summary(subscriber, rows) for subscriber, rows in sorted(by_subscriber.items())]
    global_summary = subscriber_summary("GLOBAL", normalized)
    patterns = []
    for subscriber, rows in sorted(by_subscriber.items()):
        for pattern in mistake_patterns(rows):
            patterns.append({"subscriber_id": subscriber, **pattern})
    checks = validate_ledger(normalized, summaries) + extra_checks
    summary = summarize_checks(checks)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": _now(),
        "workspace_id": _text(workspace_id) or "default",
        "mode": PREVIEW_ONLY,
        **summary,
        "ledger_row_count": len(normalized),
        "subscriber_count": len(by_subscriber),
        "unique_event_count": _event_count(normalized),
        "ledger_rows": normalized,
        "subscriber_summaries": summaries,
        "global_summary": global_summary,
        "sport_performance": group_performance(normalized, "sport"),
        "market_type_performance": group_performance(normalized, "market_type"),
        "sportsbook_performance": group_performance(normalized, "sportsbook"),
        "mistake_patterns": patterns,
        "ledger_checks": checks,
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
    report["ledger_run_id"] = stable_hash("subscriber_ledger", {"workspace_id": report["workspace_id"], "rows": normalized}, 24)
    report["ledger_hash"] = stable_hash("subscriber_ledger_hash", {key: value for key, value in report.items() if key != "generated_at_utc"}, 32)
    return report


def check_row(check_id: str, title: str, status: str, details: str = "", expected: Any = "", actual: Any = "") -> dict[str, Any]:
    return {"check_id": check_id, "title": title, "status": status, "details": details, "expected": expected, "actual": actual}


def validate_ledger(rows: Sequence[Mapping[str, Any]], summaries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    checks = [
        check_row("ledger_rows_present", "Ledger rows supplied", PASS if rows else FAIL, details=f"rows={len(rows)}"),
        check_row("subscriber_summaries_created", "Subscriber summaries created", PASS if summaries else FAIL, details=f"summaries={len(summaries)}"),
        check_row("unique_events_separated", "Unique event count separated from row count", PASS if all("unique_event_count" in summary and "row_count" in summary for summary in summaries) else FAIL),
        check_row("push_cancel_excluded_win_rate", "Win rate excludes pushes/cancels", PASS if all("win_rate_ex_push_cancel" in summary for summary in summaries) else FAIL),
        check_row("roi_present", "ROI present", PASS if all("roi" in summary for summary in summaries) else FAIL),
    ]
    unknown_count = sum(1 for row in rows if row.get("result") == RESULT_UNKNOWN)
    if unknown_count:
        checks.append(check_row("unknown_results", "Unknown result rows require review", WARN, actual=unknown_count))
    missing_events = sum(not row["event_id"] for row in rows)
    if missing_events:
        checks.append(check_row("missing_event", "Missing event identity excluded from unique counts", WARN, actual=missing_events))
    quarantined = sum(bool(row.get("accounting_quarantined")) for row in rows)
    if quarantined:
        checks.append(check_row("invalid_receipt", "Invalid or conflicting settlement fields", FAIL, actual=quarantined))
    missing_roi = sum(s["settled_row_count"] > 0 and s["roi"] is None for s in summaries)
    if missing_roi or (any(s["settled_row_count"] for s in summaries) and roi(rows) is None):
        checks.append(check_row("incomplete_receipt", "ROI unavailable for incomplete settlement accounting", WARN))
    keys = {(r["subscriber_id"].casefold(), r["ledger_id"]) for r in rows}
    checks.append(check_row("ledger_ids_unique", "Ledger IDs unique within subscriber", PASS if len(keys) == len(rows) else FAIL))
    return checks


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
    return {"ledger_status": status, "pass_count": pass_count, "warn_count": warn_count, "fail_count": fail_count}


def build_subscriber_ledger_reports_from_text(workspace_id: str | None = None, ledger_csv_text: str | None = None) -> dict[str, Any]:
    try:
        rows = parse_csv_text(ledger_csv_text)
    except (ValueError, csv.Error):
        return _build_report(normalize_workspace_id(workspace_id), [], [
            check_row("invalid_csv", "Check CSV headers, column counts and quoting", FAIL)])
    return build_subscriber_ledger_reports(workspace_id, rows)


def export_subscriber_ledger_json(report: Mapping[str, Any]) -> str:
    return json.dumps(_safe(report), sort_keys=True, indent=2)


def export_ledger_rows_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("ledger_rows") or [])


def export_subscriber_summaries_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("subscriber_summaries") or [])


def export_sport_performance_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("sport_performance") or [])


def export_market_type_performance_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("market_type_performance") or [])


def export_sportsbook_performance_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("sportsbook_performance") or [])


def export_mistake_patterns_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("mistake_patterns") or [])


def export_ledger_checks_csv(report: Mapping[str, Any]) -> str:
    return csv_from_rows(report.get("ledger_checks") or [])


def export_ledger_manifest_json(report: Mapping[str, Any]) -> str:
    manifest = {key: report.get(key) for key in ("schema_version", "workspace_id", "ledger_run_id", "ledger_hash", "generated_at_utc", "ledger_status", "ledger_row_count", "subscriber_count", "unique_event_count", "preview_only", "files_written", "live_changes")}
    return json.dumps(_safe(manifest), sort_keys=True, indent=2)
