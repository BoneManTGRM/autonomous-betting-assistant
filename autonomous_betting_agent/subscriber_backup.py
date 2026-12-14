"""Private, in-memory handoff for one operator's subscriber workspace.

The SHA-256 checksum covers the version, workspace, normalized profiles and
ledger rows in canonical UTF-8 JSON. It detects corruption. Anyone with the
file can read it or replace the checksum. Only restore your own trusted copies.
No account state, proof records, previews or cached summaries are transferred.
"""
from __future__ import annotations

import hashlib
import json

from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_ledger as ledger
from autonomous_betting_agent.commercial_platform_tools import normalize_workspace_id
from autonomous_betting_agent.security import MAX_UPLOAD_BYTES, redact_secret_text

SCHEMA_VERSION = "aba_subscriber_backup_v1"
_PAYLOAD_FIELDS = {"schema_version", "workspace_id", "profiles", "ledger_rows"}
_LIST_FIELDS = {"preferred_sports", "preferred_bet_types", "sportsbooks", "avoid_list"}
_PROFILE_FIELDS = _LIST_FIELDS | {
    "subscriber_id", "name", "enabled", "plan", "bankroll", "risk_level", "max_daily_bets",
    "max_stake_per_bet", "parlay_preference", "profit_goal", "partner", "profile_hash",
}
_LEDGER_FIELDS = {
    "ledger_id", "workspace_id", "subscriber_id", "subscriber_name", "date", "sport", "league",
    "event_id", "event", "market_type", "selection", "line", "team", "player", "prop_name",
    "sportsbook", "odds_taken", "stake", "result", "profit_loss", "fees_units", "profit_basis",
    "accounting_issues", "accounting_quarantined", "risk_level", "ev", "edge", "clv",
    "source_recommendation_id", "row_hash",
}


def _encode(value) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False).encode("utf-8")
    except (TypeError, RecursionError) as exc:
        raise ValueError("Invalid backup data") from exc


def _unique_object(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def _check_records(records: list, fields: set[str]) -> None:
    if not isinstance(records, list):
        raise ValueError("Expected a list of records")
    for record in records:
        if not isinstance(record, dict) or record.keys() != fields:
            raise ValueError("Missing or unexpected record fields")
        for field, value in record.items():
            if field in _LIST_FIELDS:
                if not isinstance(value, list) or not all(isinstance(s, str) for s in value):
                    raise ValueError("Invalid profile list")
                labels = value
            else:
                if value is not None and not isinstance(value, (str, bool, int, float)):
                    raise ValueError("Expected a scalar field")
                labels = [value] if isinstance(value, str) else []
            if any(redact_secret_text(s) != s for s in labels):
                raise ValueError("Remove credential-like text before backing up")


def _rebuild(workspace: str, payload: dict) -> tuple[list[dict], dict | None]:
    if (payload.keys() != _PAYLOAD_FIELDS or payload["schema_version"] != SCHEMA_VERSION
            or not isinstance(workspace, str) or normalize_workspace_id(workspace) != workspace
            or payload["workspace_id"] != workspace):
        raise ValueError("Check the backup version and workspace")
    profiles, rows = payload["profiles"], payload["ledger_rows"]
    _check_records(profiles, _PROFILE_FIELDS)
    _check_records(rows, _LEDGER_FIELDS)
    if not profiles and not rows:
        raise ValueError("Empty subscriber backup")

    # Compare canonical bytes because Python equality treats True, 1 and 1.0 alike.
    normalized = [signals.normalize_profile(profile) for profile in profiles]
    if profiles and (_encode(normalized) != _encode(profiles)
                     or any(c["status"] == signals.FAIL for c in signals.validate_profiles(normalized))):
        raise ValueError("Invalid or changed subscriber profiles")
    if not rows:
        return normalized, None
    report = ledger.build_subscriber_ledger_reports(workspace, rows)
    if (report["ledger_status"] not in (ledger.READY, ledger.REVIEW)
            or _encode(report["ledger_rows"]) != _encode(rows)):
        raise ValueError("Invalid or changed subscriber ledger")
    return normalized, report


def create_backup(workspace: str, profiles: list, ledger_report: dict | None) -> bytes:
    """Serialize validated session records only. Never export a partial or blocked ledger."""
    if ledger_report is not None and not isinstance(ledger_report, dict):
        raise ValueError("Invalid ledger")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "workspace_id": workspace,
        "profiles": profiles,
        "ledger_rows": ledger_report.get("ledger_rows") if ledger_report is not None else [],
    }
    _, rebuilt = _rebuild(workspace, payload)
    if ledger_report is not None:
        if not rebuilt or _encode({**ledger_report, "generated_at_utc": rebuilt["generated_at_utc"]}) != _encode(rebuilt):
            raise ValueError("Rebuild the ledger before backing up")
    data = _encode({**payload, "sha256": hashlib.sha256(_encode(payload)).hexdigest()})
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Backup exceeds the upload size limit")
    return data


def read_backup(workspace: str, data: bytes) -> tuple[list[dict], dict | None]:
    """Validate the complete payload before returning replacement session data."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_UPLOAD_BYTES:
        raise ValueError("Invalid backup size or format")
    try:
        payload = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    except RecursionError as exc:
        raise ValueError("Invalid backup nesting") from exc
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    checksum = payload.pop("sha256", None)
    if checksum != hashlib.sha256(_encode(payload)).hexdigest():
        raise ValueError("Invalid backup checksum")
    return _rebuild(workspace, payload)
