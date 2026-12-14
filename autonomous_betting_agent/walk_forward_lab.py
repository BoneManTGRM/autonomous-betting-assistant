from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import pandas as pd

from .audit import parse_float
from .accuracy_calibration import apply_calibration, parse_probability, result_from_row
from .historical_context import timed_event
from .walk_forward_backtest import GRADE_TIMES, _timestamp
from .offline_learning_validation import MIN_TRAIN_EVENTS
from .row_normalizer import safe_text


def _brier(prob: float, actual: int) -> float:
    return (prob - actual) ** 2


def _log_loss(prob: float, actual: int) -> float:
    clipped = max(0.001, min(0.999, prob))
    return -(actual * math.log(clipped) + (1 - actual) * math.log(1 - clipped))


def _segment_key(row: dict[str, Any]) -> str:
    return '|'.join([safe_text(row.get('sport')).lower(), safe_text(row.get('market_type')).lower(), safe_text(row.get('confidence_tier')).lower()])


def walk_forward_validate(frame: pd.DataFrame, *, min_train_rows: int = 10) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    data = frame.astype(object).where(frame.notna(), None)
    rows = []
    for row in data.to_dict(orient='records'):
        if row.get('manual_grade') not in (None, '') or row.get('grading_match_status') not in (None, '', 'matched', 'verified'):
            continue
        status = result_from_row(row)
        if status not in {'win', 'loss'}:
            continue
        stamp = timed_event(row)
        if stamp is None:
            continue
        prob = parse_probability(row.get('model_probability'))
        if prob is None:
            continue
        item = dict(row)
        item['_actual'] = 1 if status == 'win' else 0
        item['_model_probability'] = prob
        item['_sort_key'] = stamp[0].isoformat()
        item['_decision'] = stamp[0]
        try:
            graded = _timestamp(row, GRADE_TIMES)
        except ValueError:
            continue
        if graded is not None and graded <= stamp[1]:
            continue
        item['_grade_time'] = graded
        item['_events'] = stamp[2]
        item['_segment_key'] = _segment_key(row)
        rows.append(item)
    seen = set()
    duplicates = set()
    for item in rows:
        duplicates.update(seen.intersection(item['_events']))
        seen.update(item['_events'])
    rows = sorted((item for item in rows if duplicates.isdisjoint(item['_events'])),
                  key=lambda item: (item['_sort_key'], sorted(item['_events'])))
    output: list[dict[str, Any]] = []
    settlements = sorted((row for row in rows if row['_grade_time']), key=lambda r: r['_grade_time'])
    history_by_segment = defaultdict(list)
    cursor = 0
    for row in rows:
        while cursor < len(settlements) and settlements[cursor]['_grade_time'] < row['_decision']:
            past = settlements[cursor]
            history_by_segment[past['_segment_key']].append(past)
            cursor += 1
        segment_history = history_by_segment[row['_segment_key']]
        calibrated = row['_model_probability']
        calibration_source = 'unchanged_insufficient_settled_events'
        if len(segment_history) >= max(MIN_TRAIN_EVENTS, min_train_rows):
            calibrated_rows, _ = apply_calibration([{'model_probability': calibrated, 'sport': row.get('sport'),
                                                      'market_type': row.get('market_type')}], segment_history)
            estimate = calibrated_rows[0].get('calibrated_probability')
            if estimate not in (None, '') and float(estimate) != calibrated:
                calibrated = float(estimate)
                calibration_source = 'settled_segment_shadow'
        actual = int(row['_actual'])
        locked_price = parse_float(row.get('decimal_price'))
        profit_units = None
        if locked_price is not None and locked_price > 1:
            profit_units = round((locked_price - 1.0) if actual == 1 else -1.0, 6)
        output.append({
            'event': row.get('event', ''),
            'sport': row.get('sport', ''),
            'market_type': row.get('market_type', ''),
            'prediction': row.get('prediction', ''),
            'actual': actual,
            'model_probability': row['_model_probability'],
            'walk_forward_probability': calibrated,
            'calibration_source': calibration_source,
            'brier_model': round(_brier(row['_model_probability'], actual), 6),
            'brier_walk_forward': round(_brier(calibrated, actual), 6),
            'log_loss_model': round(_log_loss(row['_model_probability'], actual), 6),
            'log_loss_walk_forward': round(_log_loss(calibrated, actual), 6),
            'profit_units': profit_units,
            'train_rows_before_pick': cursor,
            'segment_train_rows_before_pick': len(segment_history),
            'sort_key': row['_sort_key'],
        })
    return pd.DataFrame(output)


def walk_forward_summary(frame: pd.DataFrame, *, min_train_rows: int = 10) -> dict[str, Any]:
    results = walk_forward_validate(frame, min_train_rows=min_train_rows)
    if results.empty:
        return {'tested_rows': 0, 'fitted_rows': 0, 'avg_brier_model': None, 'avg_brier_walk_forward': None, 'avg_log_loss_model': None, 'avg_log_loss_walk_forward': None, 'net_units': 0.0}
    return {
        'fitted_rows': int((results['calibration_source'] == 'settled_segment_shadow').sum()),
        'tested_rows': int(len(results)),
        'avg_brier_model': round(float(pd.to_numeric(results['brier_model'], errors='coerce').fillna(0).mean()), 6),
        'avg_brier_walk_forward': round(float(pd.to_numeric(results['brier_walk_forward'], errors='coerce').fillna(0).mean()), 6),
        'avg_log_loss_model': round(float(pd.to_numeric(results['log_loss_model'], errors='coerce').fillna(0).mean()), 6),
        'avg_log_loss_walk_forward': round(float(pd.to_numeric(results['log_loss_walk_forward'], errors='coerce').fillna(0).mean()), 6),
        'net_units': round(float(pd.to_numeric(results['profit_units'], errors='coerce').fillna(0).sum()), 6),
    }
