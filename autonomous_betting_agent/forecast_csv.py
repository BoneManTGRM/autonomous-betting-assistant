"""Keep raw forecast values intact and reject ambiguous evidence files."""
from __future__ import annotations

import csv
from typing import TextIO

from .security import MAX_CSV_COLUMNS, MAX_CSV_ROWS


def read_forecast_csv(handle: TextIO, *, normalize_headers: bool = False) -> list[dict[str, str]]:
    reader = csv.DictReader(handle, strict=True)
    headers = [name.strip().casefold().replace("-", "_").replace(" ", "_")
               for name in (reader.fieldnames or [])]
    if "" in headers or len(headers) != len(set(headers)):
        raise ValueError("CSV headers must be unique and nonempty")
    if normalize_headers and len(headers) > MAX_CSV_COLUMNS:
        raise ValueError("CSV exceeds the column limit")
    if normalize_headers:
        reader.fieldnames = headers
    rows = []
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"CSV row length differs from the header on line {reader.line_num}")
        if normalize_headers and len(rows) >= MAX_CSV_ROWS:
            raise ValueError("CSV exceeds the row limit")
        rows.append(row)
    return rows
