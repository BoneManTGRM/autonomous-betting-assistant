"""Compatibility entry point. All ticket decisions belong to the parlay engine."""
from __future__ import annotations

from typing import Any, Iterable

ES_NO_COMBO = "No se recomienda parlay"
EN_NO_COMBO = "No parlay recommended"


def combo_guard_items(rows: Iterable[Any], language: str = "en") -> list[str]:
    from .multi_leg_report import format_items

    return format_items(rows, "es" if language.lower().startswith("es") else "en", 3)
