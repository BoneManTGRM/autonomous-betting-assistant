"""Recorded subscriber activity and preview-only limits for a single workspace."""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from math import isfinite
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from . import subscriber_ledger as ledger
from .market_quote import number, utc_time

ZONE = ZoneInfo("America/Mexico_City")
LEDGERS = "aba_subscriber_ledgers"


def active_ledger(state: Mapping, workspace: str) -> dict | None:
    """Use the full accepted snapshot, independent of worksheet drafts and display filters."""
    return state.get(LEDGERS, {}).get(workspace)


def event_day(value: str) -> str:
    """A plain CSV date is a Mexico City calendar date. Times require an offset."""
    try:
        if len(value) == 10 and date.fromisoformat(value).isoformat() == value:
            return value
        stamp = utc_time(value)
        return stamp.astimezone(ZONE).date().isoformat() if stamp else ""
    except (ValueError, OverflowError, TypeError):
        return ""


def index_ledger(workspace: str, snapshot: Mapping | None) -> dict[str, list]:
    """Validate the full source once before distributing rows to recipients."""
    grouped = defaultdict(list)
    if snapshot is None:
        return grouped
    payload = {k: v for k, v in snapshot.items() if k not in ("generated_at_utc", "ledger_hash")}
    if (snapshot.get("workspace_id") != workspace or snapshot.get("schema_version") != ledger.SCHEMA_VERSION
            or snapshot.get("ledger_status") not in (ledger.READY, ledger.REVIEW)
            or snapshot.get("preview_only") is not True or snapshot.get("fail_count") != 0
            or snapshot.get("live_changes") != 0 or not isinstance(snapshot.get("ledger_rows"), list)
            or not snapshot["ledger_rows"] or snapshot.get("ledger_row_count") != len(snapshot["ledger_rows"])
            or snapshot.get("ledger_hash") != ledger.stable_hash("subscriber_ledger_hash", payload, 32)):
        raise ValueError("Invalid workspace ledger")
    identities = set()
    for row in snapshot["ledger_rows"]:
        sid = ledger.subscriber_id(row)
        key = (sid.casefold(), row.get("ledger_id"))
        if (not ledger.matches_workspace(row, workspace, require_id=True) or not sid or not key[1]
                or key in identities or row.get("accounting_quarantined") is not False):
            raise ValueError("Ambiguous ledger entry")
        identities.add(key)
        grouped[sid.casefold()].append(row)
    return grouped


def event_token(event: str) -> str:
    return hashlib.sha256(event.strip().casefold().encode()).hexdigest()[:24]


class Exposure:
    """Reserve amounts within a single preview. No reservations are saved as transactions."""

    def __init__(self, profile: Mapping[str, Any], rows: Sequence[Mapping]):
        self.limit = int(profile["max_daily_bets"])
        self.recorded = Counter()
        self.proposed = Counter()
        self.selected = 0
        self.events = set()
        self.ticket_events = set()
        self.pending = Decimal(0)
        self.block = ""
        for row in rows:
            if row["subscriber_id"] != profile["subscriber_id"]:
                self.block = "check subscriber ID capitalization"
                continue
            if row["result"] == ledger.RESULT_CANCEL:
                continue
            event = row["event_id"].strip().casefold()
            day = event_day(row["date"])
            if not event or not day:
                self.block = "check ledger event ID and date"
            self.events.add(event)
            if event.startswith("ticket:"):
                self.ticket_events.update(event.split(":")[1:])
            self.recorded[day] += 1
            if row["result"] == ledger.RESULT_PENDING:
                amount = number(row.get("stake"))
                if amount is None or amount <= 0:
                    self.block = "pending stake missing"
                else:
                    self.pending += Decimal(str(amount))
            elif row["result"] not in ledger.SETTLED_RESULTS:
                self.block = "check unresolved ledger result"
        if not isfinite(float(self.pending)):
            self.block = "check pending stakes"
        self.available = max(Decimal(0), Decimal(str(profile["bankroll"])) - self.pending)
        self.remaining = self.available

    def reserve(self, row: Mapping) -> str:
        """Return an exclusion reason or record this row in the current preview only."""
        if self.block:
            return self.block
        event = row["event_id"].strip().casefold()
        day = event_day(row["event_start_utc"])
        amount = number(row["recommended_stake"])
        if not event or not day or amount is None or amount <= 0:
            return "invalid selection or stake"
        legs = {e.strip().casefold() for e in row.get("leg_event_ids", [event])}
        if event in self.events or legs & self.events or self.ticket_events.intersection(map(event_token, legs)):
            return "event already in ledger"
        if self.selected >= self.limit or self.recorded[day] + self.proposed[day] >= self.limit:
            return "max daily bet limit"
        if Decimal(str(amount)) > self.remaining:
            return "subscriber bankroll exhausted"
        self.events.update(legs)
        self.remaining -= Decimal(str(amount))
        self.proposed[day] += 1
        self.selected += 1
        return ""

    def summary(self, rows: list) -> dict:
        days = {event_day(row["event_start_utc"]) for row in rows}
        return {
            "review_reason": self.block,
            "pending_stake": None if self.block else float(self.pending),
            "available_before_preview": None if self.block else float(self.available),
            "available_after_preview": None if self.block else float(self.remaining),
            "event_days": [
                {"event_day": day, "recorded": self.recorded[day], "in_preview": self.proposed[day],
                 "remaining": None if self.block else max(0, self.limit - self.recorded[day] - self.proposed[day])}
                for day in sorted(days) if day
            ],
        }


def validate_export_limits(intelligence: Mapping, ledger_report: Mapping, current_ledger: Mapping | None) -> None:
    """Recheck the complete set at export, including when history is hidden in the output."""
    bound = intelligence.get("exposure_ledger_hash")
    if current_ledger is not None:
        if not bound or current_ledger.get("ledger_hash") != bound:
            raise ValueError("Rebuild after ledger changes")
    if bound and ledger_report and ledger_report.get("ledger_hash") != bound:
        raise ValueError("Different ledger supplied")
    source = current_ledger if current_ledger is not None else ledger_report
    if bound and (not source or source.get("ledger_hash") != bound):
        raise ValueError("Original ledger required")
    # Legacy exports sometimes attach only undated, settled results as historical context.
    # Any dated or outstanding activity must still pass the allocation checks.
    activity = any(r.get("date") or r["result"] not in ledger.SETTLED_RESULTS
                   for r in (source or {}).get("ledger_rows", []))
    grouped = index_ledger(intelligence["workspace_id"], source if bound or activity else None)
    profiles = {p["subscriber_id"]: p for p in intelligence["profiles"]}
    for report in intelligence["subscriber_reports"]:
        sid = report["subscriber_id"]
        limits = Exposure(profiles[sid], grouped[sid.casefold()])
        for row in report["recommendations"]:
            if row["personal_action"] == "BET" and limits.reserve(row):
                raise ValueError("Active selections exceed current limits")
