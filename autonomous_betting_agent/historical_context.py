"""Chronology and event separation shared by descriptive legacy diagnostics."""
from __future__ import annotations

from typing import Any

from .accuracy_calibration import result_from_row
from .walk_forward_backtest import GRADE_TIMES, START_COLUMNS, TIME_COLUMNS, _identities, _timestamp


def timed_event(row: dict[str, Any]):
    try:
        locked = _timestamp(row, TIME_COLUMNS)
        start = _timestamp(row, START_COLUMNS)
        events = _identities(row, start)
        if locked and start and locked < start and events:
            return locked, start, events
    except ValueError:
        pass
    return None


def settled_history(row: dict[str, Any], history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Restrict a diagnostic to independently dated, uniquely represented events."""
    current = timed_event(row)
    if current is None:
        return []
    cutoff, _, held_out = current
    seen = set(held_out)
    eligible = []
    duplicates = set()
    for past in history:
        stamp = timed_event(past)
        if not stamp:
            continue
        locked, start, events = stamp
        if locked >= cutoff:
            continue
        duplicates.update(events.intersection(seen))
        seen.update(events)
        try:
            graded = _timestamp(past, GRADE_TIMES)
        except ValueError:
            continue
        if (graded and start < graded < cutoff and result_from_row(past) in {"win", "loss"}
                and past.get("grading_match_status") in (None, "", "matched", "verified")
                and past.get("manual_grade") in (None, "")):
            eligible.append((events, past))
    return [past for events, past in eligible if events.isdisjoint(duplicates)]
