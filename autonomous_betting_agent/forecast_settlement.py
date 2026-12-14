"""Owner-entered evidence for an existing pre-event forecast, never a provider verification."""
from __future__ import annotations

import json
import math
import re
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Mapping

from .grading_rules import GRADE_COLUMNS, RESOLVED_COLUMNS
from .local_calibration_review import _check_lock, review_calibration
from .market_quote import utc_time
from .report_accounting import GRADE_FIELDS, NET_FIELDS
from .row_normalizer import ALIASES, clean_key
from .sqlite_store import _json
from .storage import LocalStorage

_PENDING = {"pending", "open", "ungraded", "unsettled", "not_graded"}
_WRITABLE = {"grade", "result_status", "result", "manual_grade"}
_OUTCOMES = set(GRADE_COLUMNS) | set(GRADE_FIELDS) | {"auto_grade", "official_grade"}
_EVIDENCE = set(NET_FIELDS) | set(ALIASES["winner"]) | set(ALIASES["final_score"]) | {
    "graded_at_utc", "graded_at", "resolved_at_utc", "settled_at_utc", "settlement_method",
    "result_source_url", "result_source_name", "grade_confidence", "report_accounting_input_json",
    "units", "return_units",
}
_FLAGS = set(RESOLVED_COLUMNS) | {"independently_verified", "result_verified", "owner_confirmed_final"}


def can_settle(row: Mapping[str, Any], *, now: datetime | None = None) -> bool:
    """Require an intact lock and an explicit pending result without prior grade evidence."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or _check_lock(row, utc_time(row.get("event_start_utc")), now):
        return False
    pending = False
    for key, value in row.items():
        if value is None or (isinstance(value, float) and math.isnan(value)) or not str(value).strip():
            continue
        field = clean_key(key)
        if field in _OUTCOMES:
            # Never promote a verified/provider alias to an owner-entered result.
            if key not in _WRITABLE or clean_key(value) not in _PENDING:
                return False
            pending = True
        if field in _EVIDENCE or (field in _FLAGS and str(value).strip().lower() not in {"false", "0", "no"}):
            return False
    return pending


# Store only a direct public page reference. Never fetch or authenticate the source.
_PAGE = re.compile(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?:/[a-z0-9._~/-]*)?", re.I | re.ASCII)
_SECRET = re.compile(
    r"(?:^|[/_.-])(?:api[_-]?key|(?:access[_-]?)?token|secret|password|auth|signature|session|bearer)(?:$|[/_.-])"
    r"|/[a-z0-9]{32,}(?:[./_-]|$)|/(?:sk-|gh[pousr]_|eyJ)[a-z0-9._-]{10,}", re.I,
)


def settle_forecast(
    storage: LocalStorage, proof_id: str, grade: str, *, source_name: str, source_url: str, confirmed: bool,
) -> bool:
    """Settle once, checking the current SQLite record and repeats under the same write lock."""
    if confirmed is not True or grade not in ("win", "loss", "push", "void"):
        raise ValueError("Confirm the final result and select a valid outcome.")
    if (not isinstance(source_name, str) or not source_name.isprintable()
            or not 2 <= len(source_name.strip()) <= 120 or source_name.strip()[0] in "=+-@"):
        raise ValueError("Enter a result source name of 2 to 120 characters.")
    if (not isinstance(source_url, str) or len(source_url) > 2048 or not _PAGE.fullmatch(source_url)
            or _SECRET.search(source_url)):
        raise ValueError("Use a direct HTTPS result page without credentials, tokens, query or fragment.")
    store = storage.store
    if store is None or not proof_id:
        return False
    with closing(store.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        items = conn.execute(
            "SELECT * FROM proof_rows WHERE proof_key = ? OR proof_id = ?", (proof_id, proof_id)
        ).fetchall()
        if len(items) != 1:
            return False
        item = items[0]
        row = json.loads(item["row_json"])
        now = datetime.now(timezone.utc)
        if (item["proof_key"] != proof_id or item["proof_id"] != proof_id
                or any(item[key] != row.get(key) for key in ("proof_id", "proof_hash", "ledger_type", "locked_at_utc"))
                or utc_time(item["event_start_time"]) != utc_time(row.get("event_start_utc"))
                or clean_key(item["grade"]) not in _PENDING or not can_settle(row, now=now)):
            return False

        # Include other ledgers in the same repeat check as the accuracy report.
        start = utc_time(row["event_start_utc"])
        peers = conn.execute("SELECT row_json FROM proof_rows WHERE proof_key <> ?", (proof_id,))
        cohort = [row]
        for peer in peers:
            other = json.loads(peer["row_json"])
            if other.get("proof_id") == proof_id:
                return False
            if utc_time(other.get("event_start_utc")) == start:
                cohort.append(other)
        if review_calibration(cohort, now=now)["decisions"][0]["reason"] != "unresolved":
            return False

        stamp = datetime.now(timezone.utc).isoformat()
        row.update(grade=grade, manual_grade=grade, result=grade, result_status=grade,
                   settlement_method="owner_manual", owner_confirmed_final=True,
                   independently_verified=False, grade_confidence="manual", graded_at_utc=stamp,
                   result_source_name=source_name.strip(), result_source_url=source_url)
        conn.execute(
            "UPDATE proof_rows SET grade = ?, row_json = ?, updated_at_utc = ? WHERE proof_key = ?",
            (grade, _json(row), stamp, proof_id),
        )
        store.add_audit_event("forecast_settled_manual", row, f"Owner recorded {grade}", conn=conn)
        return True
