from __future__ import annotations

import os
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any

import pandas as pd

from .auto_learning_cycle import run_auto_learning_cycle
from .auto_result_grading_tools import odds_scores_to_result_frame
from .commercial_platform_tools import filter_locked_proof_rows, load_persistent_ledger, save_persistent_ledger
from .live_odds import _get_json, validate_api_key
from .odds_lock_tools import profit_units as compute_profit_units
from .row_normalizer import safe_text
from .result_grading_v2 import automatic_identity_issue, grade_pick, _result_evidence, _has_manual_result

RESOLVED_STATUSES = {'win', 'loss', 'void', 'push', 'cancelled', 'canceled'}


def _secret(*names: str) -> str:
    try:
        import streamlit as st
        for name in names:
            value = str(st.secrets.get(name, '')).strip()
            if value:
                return value
    except Exception:
        pass
    for name in names:
        value = os.getenv(name, '').strip()
        if value:
            return value
    return ''


def _api_key(override: str = '') -> str:
    key = str(override or '').strip() or _secret('THE_ODDS_API_KEY', 'ODDS_API_KEY')
    return validate_api_key(key)


def _clean(value: Any) -> str:
    return ' '.join(str(value or '').lower().replace('-', ' ').replace('_', ' ').replace('@', ' at ').split())


def _sim(left: Any, right: Any) -> float:
    a, b = _clean(left), _clean(right)
    if not a or not b:
        return 0.0
    if a == b or a in b or b in a:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _date_prefix(value: Any) -> str:
    text = safe_text(value)
    return text[:10] if len(text) >= 10 else ''


def _match_event(ledger_row: dict[str, Any], result_rows: list[dict[str, Any]], threshold: float) -> tuple[dict[str, Any] | None, float]:
    best = None
    best_score = 0.0
    ledger_event = safe_text(ledger_row.get('event'))
    ledger_sport = safe_text(ledger_row.get('sport') or ledger_row.get('sport_key'))
    ledger_date = _date_prefix(ledger_row.get('event_start_utc') or ledger_row.get('commence_time') or ledger_row.get('start'))
    candidates = [r for r in result_rows if not automatic_identity_issue(ledger_row, r)]
    if len({_result_evidence(r) for r in candidates}) != 1:
        return None, 0.0
    for result in candidates:
        event_score = _sim(ledger_event, result.get('event'))
        sport_score = max(_sim(ledger_sport, result.get('sport')), _sim(ledger_row.get('sport_key'), result.get('sport_key')))
        result_date = _date_prefix(result.get('event_start_utc'))
        date_score = 1.0 if ledger_date and result_date and ledger_date == result_date else 0.0
        score = event_score * 0.70 + sport_score * 0.15 + date_score * 0.15
        if score > best_score:
            best_score = score
            best = result
    if best is not None and best_score >= float(threshold):
        return best, best_score
    return None, best_score


def pending_sport_keys(ledger: pd.DataFrame) -> list[str]:
    if ledger.empty:
        return []
    rows = []
    for row in ledger.to_dict(orient='records'):
        status = _clean(row.get('result_status'))
        if status in RESOLVED_STATUSES:
            continue
        key = safe_text(row.get('sport_key'))
        if key and key not in rows:
            rows.append(key)
    return rows


def fetch_completed_results(api_key: str, sport_keys: list[str], *, days_from: int = 3) -> tuple[pd.DataFrame, dict[str, Any]]:
    frames: list[pd.DataFrame] = []
    errors: dict[str, str] = {}
    for sport_key in sport_keys:
        try:
            payload = _get_json(f'/v4/sports/{sport_key}/scores/', {'apiKey': api_key, 'daysFrom': int(days_from), 'dateFormat': 'iso'})
            frame = odds_scores_to_result_frame(payload)
            if not frame.empty:
                frames.append(frame)
        except Exception as exc:
            errors[sport_key] = type(exc).__name__
    if not frames:
        return pd.DataFrame(), {'sport_keys': sport_keys, 'errors': errors, 'result_rows': 0}
    results = pd.concat(frames, ignore_index=True, sort=False).drop_duplicates()
    return results, {'sport_keys': sport_keys, 'errors': errors, 'result_rows': int(len(results))}


def apply_fuzzy_result_updates(ledger: pd.DataFrame, results: pd.DataFrame, *, threshold: float = 0.86) -> tuple[pd.DataFrame, dict[str, Any]]:
    locked = filter_locked_proof_rows(ledger)
    if locked.empty or results.empty:
        return locked, {'updated_rows': 0, 'matched_rows': 0, 'needs_review': 0}
    result_rows = results.to_dict(orient='records')
    updated_rows: list[dict[str, Any]] = []
    updated = 0
    matched = 0
    needs_review = 0
    wins = losses = voids = 0
    for row in locked.to_dict(orient='records'):
        item = dict(row)
        status = _clean(item.get('result_status'))
        if status in RESOLVED_STATUSES or _has_manual_result(item):
            updated_rows.append(item)
            continue
        match, confidence = _match_event(item, result_rows, threshold)
        item['auto_result_match_confidence'] = round(confidence, 4)
        if match is None:
            item['auto_result_status'] = 'needs_review_no_match'
            needs_review += 1
            updated_rows.append(item)
            continue
        matched += 1
        result = grade_pick(item, match)
        item['auto_result_status'] = result
        if result not in ('win', 'loss', 'void'):
            needs_review += 1
            updated_rows.append(item)
            continue
        item['matched_event'] = safe_text(match.get('event'))
        item['winner'] = safe_text(match.get('winner'))
        item['final_score'] = safe_text(match.get('final_score'))
        item['home_score'] = match.get('home_score')
        item['away_score'] = match.get('away_score')
        item['result_status'] = result
        item['graded_at_utc'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
        item['profit_units'] = compute_profit_units(item)
        updated += 1
        wins += int(result == 'win')
        losses += int(result == 'loss')
        voids += int(result == 'void')
        updated_rows.append(item)
    frame = filter_locked_proof_rows(pd.DataFrame(updated_rows))
    return frame, {'updated_rows': updated, 'matched_rows': matched, 'needs_review': needs_review, 'wins_added': wins, 'losses_added': losses, 'voids_added': voids}


def run_auto_result_sync(
    workspace_id: Any = 'test_01',
    *,
    api_key_override: str = '',
    days_from: int = 3,
    threshold: float = 0.86,
    run_learning_after: bool = True,
) -> dict[str, Any]:
    ledger = load_persistent_ledger(workspace_id=workspace_id)
    locked = filter_locked_proof_rows(ledger)
    sports = pending_sport_keys(locked)
    if not sports:
        return {'status': 'no_pending_sports', 'updated_rows': 0, 'sport_keys': []}
    api_key = _api_key(api_key_override)
    if not api_key:
        return {'status': 'missing_api_key', 'updated_rows': 0, 'sport_keys': sports}
    results, fetch_stats = fetch_completed_results(api_key, sports, days_from=days_from)
    if results.empty:
        return {'status': 'no_completed_results', 'updated_rows': 0, **fetch_stats}
    updated, stats = apply_fuzzy_result_updates(locked, results, threshold=threshold)
    save_persistent_ledger(updated, workspace_id=workspace_id)
    payload = {'status': 'ok', **fetch_stats, **stats}
    if run_learning_after and stats.get('updated_rows', 0) > 0:
        payload['learning'] = run_auto_learning_cycle(workspace_id=workspace_id)
    return payload
