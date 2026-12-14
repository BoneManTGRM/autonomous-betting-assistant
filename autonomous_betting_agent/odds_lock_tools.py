from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

import pandas as pd

from .ledger_types import is_research_or_learning
from .market_optimizer_preview import calibrated_probability, event_key
from .market_quote import (
    MAX_AGE, PRICE_TIMES, START_FIELDS, SUPPORTED_MARKETS, TRUE,
    decimal_odds, market_name, number, review_quote, utc_time,
)
from .report_accounting import GRADE_FIELDS, SETTLED, _grade
from .value_math import lacks_sports_support, odds_market_fresh, odds_source_verified
from .row_normalizer import normalize_frame, probability_value, result_status, safe_text

PUBLIC_COLUMNS = [
    'proof_id', 'locked_at_utc', 'event_start_utc', 'event', 'sport', 'market_type',
    'prediction', 'decimal_price', 'bookmaker', 'odds_source', 'stake_units', 'public_confidence',
    'public_reason', 'result_status', 'profit_units',
]
PRIVATE_COLUMNS = [
    'proof_id', 'locked_at_utc', 'event_start_utc', 'event', 'sport', 'sport_key',
    'market_type', 'prediction', 'volume_tier', 'model_probability', 'decimal_price',
    '_robust_decimal_price', 'implied_probability', 'model_edge', 'expected_value_per_unit',
    '_robust_expected_value', 'ultra80_profit_at_80_percent', '_robust_profit_at_80_percent',
    '_price_range_risk', 'bookmaker', 'odds_source', 'agent_decision', 'agent_score',
    'scanner_strength_score', 'stake_units', 'kelly_fraction', 'proof_hash', 'proof_status',
    'result_status', 'profit_units',
]
# Carry only allowlisted evidence when present, never arbitrary upload columns.
PRIVATE_AUDIT_FIELDS = (
    'event_id', 'event_start_time', 'line_point', 'graded_at_utc', 'ledger_type', 'decision',
    'watch_only', 'research_only', 'learning_only', 'backfill', 'official_ev_pick', 'official_lock_ready',
    'lock_ready', 'lock_blockers', 'official_lock_blockers', 'profit_official_ok', 'local_duplicate_copy',
    'audit_status', 'odds_audit_status', 'odds_verified', 'price_verified', 'market_verified',
    'provider_verified', 'current_provider_verified', 'odds_value_supported', 'quote_matched',
    'provider', 'provider_event_id', 'price_timestamp', 'odds_timestamp', 'expires_at_utc',
    'manual_attestation', 'verification_method', 'source_mode', 'source_type', 'proof_source_type',
    'proof_type', 'row_type', 'report_source_mode', 'report_source', 'source_file', 'data_source',
    'model_probability_source', 'raw_model_probability_source', 'calibrated_probability_source',
    'probability_source', 'sports_analysis_supported', 'sports_analysis_passed', 'model_supported',
    'ara_requires_independent_probability', 'is_demo', 'demo', 'demo_data', 'is_demo_data', 'is_fixture',
    'synthetic', 'synthetic_fixture', 'is_synthetic', 'demonstration_mode', 'fallback_used',
    'report_accounting_quarantined', 'quarantine', 'duplicate_quote', 'unsupported_market',
    'final_action', 'source_action', 'final_recommendation_gate', 'final_recommendation', 'final_decision',
    'recommended_action', 'publish_ready', 'official_publish_ready',
) + GRADE_FIELDS
REQUIRED_OFFICIAL_LOCK_FIELDS = ['event', 'prediction', 'model_probability', 'decimal_price']
ULTRA80_LOCK_CAP_UNITS = 0.35
MAX_VOLUME_LOCK_CAP_UNITS = 0.25
RESERVE_LOCK_CAP_UNITS = 0.10


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def parse_datetime_utc(value: Any) -> datetime | None:
    text = safe_text(value)
    if not text:
        return None
    try:
        if text.endswith('Z'):
            text = text[:-1] + '+00:00'
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        return None


def decimal_to_implied(decimal_price: Any) -> float | None:
    try:
        price = float(decimal_price)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(price) or price <= 1.0:
        return None
    return round(1.0 / price, 6)


def bookmaker_or_source(row: Mapping[str, Any]) -> str:
    return safe_text(row.get('bookmaker')) or safe_text(row.get('odds_source')) or safe_text(row.get('source'))


def _safe_float(value: Any) -> float | None:
    return number(value)


def model_edge(row: Mapping[str, Any]) -> float | None:
    probability = probability_value(row)
    price = _safe_float(row.get('decimal_price'))
    if probability is None or price is None or price <= 1.0:
        return None
    return round(probability - 1.0 / price, 6)


def expected_value(row: Mapping[str, Any]) -> float | None:
    probability = probability_value(row)
    price = _safe_float(row.get('decimal_price'))
    if probability is None or price is None or price <= 1.0:
        return None
    return round(probability * price - 1.0, 6)


def _conservative_price(row: Mapping[str, Any]) -> float | None:
    """An uploaded robust estimate can never improve on the price being locked."""
    prices = [_safe_float(row.get('decimal_price'))]
    for key in ('_robust_decimal_price', 'robust_decimal_price', 'worst_price', 'average_price'):
        if safe_text(row.get(key)):
            prices.append(_safe_float(row[key]))
    if any(value is None or value <= 1 for value in prices):
        return None
    return min(prices)


def robust_expected_value(row: Mapping[str, Any]) -> float | None:
    probability = probability_value(row)
    price = _conservative_price(row)
    if probability is None or price is None:
        return None
    return round(probability * price - 1.0, 6)


def robust_profit_at_80(row: Mapping[str, Any]) -> float | None:
    price = _conservative_price(row)
    return None if price is None else round(0.80 * price - 1.0, 6)


def price_range_risk(row: Mapping[str, Any]) -> float | None:
    conservative = _conservative_price(row)
    if conservative is None:
        return None
    best = max(_safe_float(row.get('best_price')) or 0, float(row['decimal_price']))
    spread = round(best - conservative, 12)
    for key in ('_price_range_risk', 'price_range_risk', 'price_range'):
        if safe_text(row.get(key)):
            risk = _safe_float(row[key])
            if risk is None or risk < 0:
                return None
            spread = max(spread, risk)
    return spread


def _refresh_value_columns(item: dict[str, Any]) -> None:
    # Use only the lock probability and actual quote. A decimal return may
    # exceed 1, so guessing percentage units from its magnitude is unsafe.
    edge = model_edge(item)
    ev = expected_value(item)
    robust = robust_expected_value(item)
    profit80 = robust_profit_at_80(item)
    item.update(implied_probability=decimal_to_implied(item.get('decimal_price')),
                model_edge=edge, expected_value_per_unit=ev, computed_ev_decimal=ev,
                _robust_expected_value=robust, _robust_profit_at_80_percent=profit80,
                _price_range_risk=price_range_risk(item))
    for fields, value in (
        (('model_market_edge', 'edge_probability', 'edge'), edge),
        (('ev', 'estimated_ev_decimal', 'profit_expected_value'), ev),
        (('robust_expected_value', 'robust_expected_value_per_unit'), robust),
        (('robust_profit_at_80_percent',), profit80),
    ):
        for field in fields:
            if field in item:
                item[field] = value


def kelly_fraction(probability: float | None, decimal_price: float | None) -> float:
    if probability is None or decimal_price is None or decimal_price <= 1.0:
        return 0.0
    b = decimal_price - 1.0
    q = 1.0 - probability
    fraction = (b * probability - q) / b
    return round(max(0.0, fraction), 6)


def tier_cap(row: Mapping[str, Any], *, max_units: float) -> float:
    tier = safe_text(row.get('volume_tier')).lower()
    ultra = safe_text(row.get('ultra80_candidate')).lower() in {'true', '1', 'yes', 'pass'}
    cap = _safe_float(max_units) or 0.0
    for key in ('recommended_stake_units', 'suggested_stake_units'):
        if safe_text(row.get(key)):
            cap = min(cap, _safe_float(row[key]) or 0.0)
    if ultra or tier.startswith('a_') or 'strict_ultra80' in tier:
        cap = min(cap, ULTRA80_LOCK_CAP_UNITS)
    elif tier.startswith('b_') or 'max_profitable' in tier:
        cap = min(cap, MAX_VOLUME_LOCK_CAP_UNITS)
    elif tier.startswith('c_') or 'reserve' in tier:
        cap = min(cap, RESERVE_LOCK_CAP_UNITS)
    return max(0.0, cap)


def _declared_quote_issue(row: Mapping[str, Any], now: datetime) -> bool:
    """Check structured handoffs against the same receipt as subscriber reports."""
    price = _safe_float(row.get('decimal_price'))
    if price is None or decimal_odds(row) != price:
        return True
    if safe_text(row.get('minimum_playable_odds')):
        minimum = _safe_float(row['minimum_playable_odds'])
        if minimum is None or minimum <= 1 or price < minimum:
            return True
    if safe_text(row.get('expires_at_utc')):
        expiry = utc_time(row['expires_at_utc'])
        if not expiry or expiry <= now:
            return True
    # Legacy book/price rows carry no verification claim. A declared receipt
    # must supply all of its evidence, including an actual observation time.
    if not any(safe_text(row.get(k)) for k in (
        'source_mode', 'report_source_mode', 'provider_verified', 'current_provider_verified',
        'manual_attestation', 'operator_attestation', 'price_attested', 'price_verified', 'odds_verified',
    )):
        return False
    probability = probability_value(row)
    selected = calibrated_probability({**row, 'model_probability': probability})
    kind = market_name(row.get('market_type'))
    if kind not in SUPPORTED_MARKETS or selected is None or selected * price <= 1:
        return True
    scored = {
        'event_id': event_key(row), 'event': safe_text(row.get('event')),
        'sport': safe_text(row.get('sport')), 'market_type': kind,
        'sportsbook': safe_text(row.get('bookmaker')), 'selection': safe_text(row.get('prediction')),
        'decimal_odds': price, 'model_probability': probability, 'calibrated_probability': selected,
        'calibrated_edge': selected - 1 / price, 'ev': selected * price - 1,
    }
    if any(safe_text(row.get(key)) and safe_text(row[key]).casefold() != scored[field].casefold()
           for field, key in (('sportsbook', 'sportsbook'), ('selection', 'selection'), ('selection', 'pick'))):
        return True
    _, issues = review_quote(row, scored, now)
    return bool(issues)


def has_lock_restriction(row: Mapping[str, Any]) -> bool:
    """Static source vetoes apply both before locking and when auditing old proof."""
    def token(key: str) -> str:
        return '_'.join(safe_text(row.get(key)).lower().replace('-', ' ').split())

    if any(token(k) in {'false', '0', '0.0', 'no', 'n', 'off'} for k in (
        'lock_ready', 'official_lock_ready', 'official_ev_pick', 'profit_official_ok',
        'market_verified', 'price_verified', 'odds_value_supported', 'quote_matched', 'model_supported',
        'sports_analysis_passed', 'official_publish_ready', 'publish_ready',
    )):
        return True
    if any(token(k) in TRUE for k in ('watch_only', 'research_only', 'learning_only', 'is_demo',
            'is_fixture', 'is_synthetic', 'fallback_used', 'report_accounting_quarantined', 'quarantine',
            'ara_requires_independent_probability', 'unsupported_market', 'duplicate_quote', 'demo',
            'is_demo_data', 'demo_data', 'synthetic', 'synthetic_fixture', 'demonstration_mode')):
        return True
    if any(token(k).startswith(('watch', 'research', 'no_bet', 'no_play', 'skip', 'avoid', 'blocked',
            'reject', 'data_warning', 'wait_for', 'pass', 'audit_only', 'do_not', 'decline')) for k in (
        'agent_decision', 'decision', 'final_action', 'source_action', 'final_recommendation_gate',
        'final_recommendation', 'final_decision', 'recommended_action',
    )):
        return True
    if token('audit_status') not in {'', 'pass', 'ok', 'verified', 'clean'} or token('lock_blockers'):
        return True
    if lacks_sports_support(row):
        return True
    for key in ('model_probability_source', 'probability_source', 'raw_model_probability_source',
                'calibrated_probability_source'):
        source = token(key)
        if source in {'market', 'price', 'odds'} or any(label in source for label in (
            'market_baseline', 'market_only', 'market_probability', 'base_market', 'implied', 'price_only',
            'odds_only', 'consensus', 'no_vig', 'novig', 'fallback', 'confidence',
        )):
            return True
    return False


def _watch_only(row: Mapping[str, Any]) -> bool:
    # Pandas fills optional fields of heterogeneous uploads with NaN or NA.
    # Remove those cells before testing flags, aliases and timestamps.
    data = {key: value for key, value in row.items() if safe_text(value)}
    if has_lock_restriction(data) or not odds_source_verified(data, _safe_float(data.get('decimal_price'))):
        return True
    if any(safe_text(data.get(k)).lower() in {'stale', 'expired', 'suspended', 'closed', 'unavailable', 'blocked', 'mismatch'}
           for k in ('market_status', 'price_status', 'line_status', 'odds_status', 'provider_match_status')):
        return True
    now = datetime.now(timezone.utc)
    timestamps = [utc_time(data[key]) for key in PRICE_TIMES if key in data]
    if timestamps and (None in timestamps or len(set(timestamps)) != 1
                       or not timedelta(0) <= now - timestamps[0] < MAX_AGE):
        return True
    if not timestamps and safe_text(data.get('prediction_timestamp')) and not utc_time(data['prediction_timestamp']):
        return True
    return not odds_market_fresh(data) or _declared_quote_issue(data, now)


def recommended_stake_units(row: Mapping[str, Any], *, max_units: float = 0.5, risk_multiplier: float = 0.15) -> float:
    if _watch_only(row) or is_research_or_learning(row) or _value_blockers(row):
        return 0.0
    return _eligible_stake(row, max_units=max_units, risk_multiplier=risk_multiplier)


def _eligible_stake(row: Mapping[str, Any], *, max_units: float, risk_multiplier: float = 0.15) -> float:
    if (_safe_float(risk_multiplier) or 0) <= 0:
        return 0.0
    probability = probability_value(row, 'model_probability')
    price = _safe_float(row.get('decimal_price'))
    fraction = kelly_fraction(probability, price)
    if fraction <= 0:
        return 0.0
    agent_decision = (safe_text(row.get('agent_decision')) or safe_text(row.get('decision'))).lower()
    agent_score = _safe_float(row.get('agent_score')) or 0.0
    scanner_score = _safe_float(row.get('scanner_strength_score')) or 0.0
    robust_ev = robust_expected_value(row)
    risk = price_range_risk(row)
    cap = tier_cap(row, max_units=max_units)
    base_units = fraction * 10.0 * float(risk_multiplier)
    if agent_decision == 'play_strong':
        base_units *= 1.15
    elif agent_decision == 'play_small':
        base_units *= 0.65
    elif agent_decision:
        base_units *= 0.20
    if agent_score >= 80:
        base_units *= 1.10
    if scanner_score >= 80:
        base_units *= 1.05
    if robust_ev < 0.015:
        base_units *= 0.50
    if risk > 0.35:
        base_units *= 0.50
    return min(cap, round(base_units, 2))


def proof_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = {
        'locked_at_utc': safe_text(row.get('locked_at_utc')),
        'event_start_utc': safe_text(row.get('event_start_utc')),
        'event': safe_text(row.get('event')),
        'sport': safe_text(row.get('sport')),
        'market_type': safe_text(row.get('market_type')),
        'prediction': safe_text(row.get('prediction')),
        'model_probability': safe_text(row.get('model_probability')),
        'decimal_price': safe_text(row.get('decimal_price')),
        'bookmaker': bookmaker_or_source(row),
        'odds_source': safe_text(row.get('odds_source')),
        'agent_decision': safe_text(row.get('agent_decision') or row.get('decision')),
        'stake_units': safe_text(row.get('stake_units')),
    }
    return payload


def proof_hash(row: Mapping[str, Any]) -> str:
    payload = proof_payload(row)
    body = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def proof_id_from_hash(hash_value: str) -> str:
    return f'OLP-{hash_value[:12].upper()}'


def lock_status(row: Mapping[str, Any], locked_at: datetime | None = None) -> str:
    start = parse_datetime_utc(row.get('event_start_utc'))
    locked = locked_at or parse_datetime_utc(row.get('locked_at_utc'))
    if start is None:
        return 'locked_without_verified_start'
    if locked is None:
        return 'missing_lock_time'
    if locked < start:
        return 'locked_before_start'
    return 'invalid_after_start'


def _value_blockers(row: Mapping[str, Any]) -> list[str]:
    blockers = []
    edge = model_edge(row)
    ev = expected_value(row)
    robust_ev = robust_expected_value(row)
    robust_profit = robust_profit_at_80(row)
    risk = price_range_risk(row)
    tier = safe_text(row.get('volume_tier')).lower()
    if (edge or 0) <= 0 or (ev or 0) <= 0:
        blockers.append('no_positive_value')
    if edge is not None and edge < 0:
        blockers.append('negative_model_edge')
    if ev is not None and ev < 0:
        blockers.append('negative_expected_value')
    if robust_profit is None and decimal_to_implied(row.get('decimal_price')) is not None:
        blockers.append('invalid_robust_price')
    if robust_ev is not None and robust_ev <= 0:
        blockers.append('robust_ev_below_0')
    if robust_profit is not None and robust_profit <= 0:
        blockers.append('robust_profit80_below_0')
    if tier.startswith('a_') and robust_ev is not None:
        # Apply the gate before rounding the value for display.
        raw_ev = probability_value(row) * _conservative_price(row) - 1
        if raw_ev < 0.015 and not math.isclose(raw_ev, 0.015, rel_tol=0, abs_tol=1e-14):
            blockers.append('strict_robust_ev_below_1_5pct')
    if risk is None:
        if robust_profit is not None:
            blockers.append('invalid_price_range_risk')
    elif risk > 0.50:
        blockers.append('price_range_risk_too_high')
    elif tier.startswith(('a_', 'b_')) and risk > 0.35:
        blockers.append('price_range_risk_above_profit_mode_limit')
    return blockers


def lock_blockers(row: Mapping[str, Any], *, require_future: bool = False, locked_at: datetime | None = None) -> list[str]:
    blockers = _value_blockers(row)
    if _watch_only(row):
        blockers.append('watch_only')
    if is_research_or_learning(row):
        blockers.append('research_only')
    for field in REQUIRED_OFFICIAL_LOCK_FIELDS:
        if not safe_text(row.get(field)):
            blockers.append(f'missing_{field}')
    source = bookmaker_or_source(row)
    if not source or source == safe_text(row.get('source_file')):
        blockers.append('missing_bookmaker_or_odds_source')
    if probability_value(row) is None:
        blockers.append('invalid_model_probability')
    if tier_cap(row, max_units=1.0) <= 0:
        blockers.append('no_eligible_stake')
    if decimal_to_implied(row.get('decimal_price')) is None:
        blockers.append('invalid_decimal_price')
    if require_future:
        start = utc_time(row.get('event_start_utc'))
        status = lock_status(row, locked_at=locked_at)
        if status != 'locked_before_start':
            blockers.append(status)
        elif not start or any(utc_time(row[k]) != start for k in START_FIELDS if safe_text(row.get(k))):
            blockers.append('unverified_event_start')
        if (result_status(row) in {'win', 'loss', 'void'}
                or any(_grade(row[k]) in SETTLED for k in GRADE_FIELDS if k != 'outcome' and k in row)
                or any(safe_text(row.get(k)) for k in ('graded_at_utc', 'final_winner', 'verified_final_result'))):
            blockers.append('already_graded')
        if (any(safe_text(row.get(k)).lower() in TRUE for k in ('is_live', 'live', 'in_play'))
                or any(safe_text(row.get(k)).lower() in {'live', 'in_play', 'in progress', 'started',
                        'final', 'finished', 'completed', 'settled', 'graded', 'cancelled', 'canceled', 'postponed'}
                       for k in ('status', 'event_status', 'game_status', 'market_status'))):
            blockers.append('event_not_upcoming')
    return sorted(set(blockers))


def _decision_candidate(row: Mapping[str, Any]) -> bool:
    decision = (safe_text(row.get('agent_decision')) or safe_text(row.get('decision'))).lower()
    lock_ready = safe_text(row.get('lock_ready')).lower() in {'true', '1', 'yes', 'y'}
    ultra = safe_text(row.get('ultra80_candidate')).lower() in {'true', '1', 'yes', 'pass'}
    tier = safe_text(row.get('volume_tier')).lower()
    return ultra or tier.startswith(('a_', 'b_')) or lock_ready or decision in {'play_strong', 'play_small'}


def prepare_lock_candidates(
    frame: pd.DataFrame | list[dict[str, Any]],
    *,
    max_units: float = 0.5,
    include_watch: bool = False,
    strict: bool = False,
    require_future: bool = False,
) -> pd.DataFrame:
    raw = pd.DataFrame(frame) if isinstance(frame, list) else frame
    normalized = normalize_frame(raw) if raw is not None and not raw.empty else pd.DataFrame()
    if normalized.empty:
        return pd.DataFrame()
    now = datetime.now(timezone.utc)
    rows = []
    for row in normalized.to_dict(orient='records'):
        item = dict(row)
        blockers = lock_blockers(item, require_future=require_future, locked_at=now)
        if 'watch_only' in blockers or not _decision_candidate(row):
            if not include_watch:
                continue
            item['agent_decision'] = 'watch_only'
            item['decision'] = 'watch_only'
            if 'watch_only' not in blockers:
                blockers.append('watch_only')
        if not safe_text(item.get('agent_decision')):
            item['agent_decision'] = safe_text(item.get('decision'))
        if not safe_text(item.get('bookmaker')) and bookmaker_or_source(item):
            item['bookmaker'] = bookmaker_or_source(item)
        probability = probability_value(item)
        if probability is not None:
            item['model_probability'] = probability
        item['prelock_status'] = lock_status(item, locked_at=now)
        # Non-strict legacy simulations can lack a source. Never size a blocked
        # future-only candidate or reinstate a rejected stake via a fallback.
        legacy = not require_future and not strict and blockers == ['missing_bookmaker_or_odds_source']
        stake = _eligible_stake(item, max_units=max_units) if not blockers or legacy else 0.0
        if not blockers and stake <= 0:
            blockers.append('no_eligible_stake')
        item['stake_units'] = stake
        _refresh_value_columns(item)
        item['lock_blockers'] = '; '.join(blockers)
        item['official_lock_ready'] = not blockers
        item['public_confidence'] = 'Watch' if blockers else _eligible_confidence(item)
        item['public_reason'] = public_reason(item)
        if strict and blockers:
            continue
        rows.append(item)
    return pd.DataFrame(rows)


def lock_rows(
    frame: pd.DataFrame | list[dict[str, Any]],
    *,
    analyst: str = '',
    max_units: float = 0.5,
    include_watch: bool = False,
    strict: bool = False,
    require_future: bool = False,
) -> pd.DataFrame:
    candidates = prepare_lock_candidates(frame, max_units=max_units, include_watch=include_watch,
                                         strict=strict, require_future=require_future)
    if candidates.empty:
        return pd.DataFrame()
    locked_time = now_utc()
    locked_dt = parse_datetime_utc(locked_time)
    rows = []
    for row in candidates.to_dict(orient='records'):
        item = dict(row)
        blockers = safe_text(item.get('lock_blockers')).split('; ') if safe_text(item.get('lock_blockers')) else []
        # Never promote a rejected preview. Recheck eligible quotes at lock time.
        if not blockers:
            blockers = lock_blockers(item, require_future=require_future, locked_at=locked_dt)
        if strict and blockers:
            continue
        item['locked_at_utc'] = locked_time
        item['analyst'] = analyst or 'private_analyst'
        if require_future and blockers:
            item['stake_units'] = 0.0
        price = _safe_float(item.get('decimal_price'))
        item['kelly_fraction'] = 0.0 if blockers else kelly_fraction(probability_value(item), price)
        item['proof_status'] = lock_status(item, locked_at=locked_dt)
        item['lock_blockers'] = '; '.join(blockers)
        item['official_lock_ready'] = not blockers
        item['public_confidence'] = 'Watch' if blockers else _eligible_confidence(item)
        item['public_reason'] = public_reason(item)
        item['result_status'] = result_status(item)
        if strict and require_future and not blockers and not item['result_status']:
            item['result_status'] = 'pending'
        item['profit_units'] = profit_units(item)
        item['proof_hash'] = proof_hash(item)
        item['proof_id'] = proof_id_from_hash(item['proof_hash'])
        rows.append(item)
    return pd.DataFrame(rows)


def profit_units(row: Mapping[str, Any]) -> float | None:
    status = result_status(row)
    if status not in {'win', 'loss', 'void'}:
        return None
    stake = _safe_float(row.get('stake_units'))
    if stake is None:
        if safe_text(row.get('stake_units')):
            return None
        stake = 1.0
    if stake < 0:
        return None
    price = _safe_float(row.get('decimal_price'))
    if status == 'void':
        return 0.0
    if status == 'loss':
        return round(-stake, 4)
    if price is None or price <= 1.0:
        return None
    profit = stake * (price - 1.0)
    return round(profit, 4) if math.isfinite(profit) else None


def update_profit_columns(frame: pd.DataFrame | list[dict[str, Any]]) -> pd.DataFrame:
    raw = pd.DataFrame(frame) if isinstance(frame, list) else frame
    normalized = normalize_frame(raw) if raw is not None and not raw.empty else pd.DataFrame()
    if normalized.empty:
        return pd.DataFrame()
    rows = []
    for row in normalized.to_dict(orient='records'):
        item = dict(row)
        if not safe_text(item.get('bookmaker')) and bookmaker_or_source(item):
            item['bookmaker'] = bookmaker_or_source(item)
        item['result_status'] = result_status(item)
        item['profit_units'] = profit_units(item)
        _refresh_value_columns(item)
        rows.append(item)
    return pd.DataFrame(rows)


def summarize_locked_picks(frame: pd.DataFrame | list[dict[str, Any]]) -> dict[str, Any]:
    enriched = update_profit_columns(frame)
    if enriched.empty:
        return {
            'locked_picks': 0, 'resolved_picks': 0, 'wins': 0, 'losses': 0,
            'pushes': 0, 'hit_rate': None, 'total_staked_units': 0.0,
            'profit_units': 0.0, 'roi': None, 'avg_decimal_price': None,
            'avg_model_probability': None, 'avg_edge': None, 'valid_before_start': 0,
        }
    status = enriched['result_status'].astype(str).str.lower() if 'result_status' in enriched else pd.Series(dtype=str)
    resolved_mask = status.isin(['win', 'loss'])
    wins = int(status.eq('win').sum())
    losses = int(status.eq('loss').sum())
    pushes = int(status.isin(['void', 'push']).sum())
    resolved = wins + losses
    stake = pd.to_numeric(enriched.get('stake_units', pd.Series(dtype=float)), errors='coerce').fillna(1.0)
    staked_resolved = float(stake[resolved_mask].sum()) if len(stake) == len(enriched) else 0.0
    profit = pd.to_numeric(enriched.get('profit_units', pd.Series(dtype=float)), errors='coerce').fillna(0.0)
    profit_total = float(profit[resolved_mask].sum()) if len(profit) == len(enriched) else float(profit.sum())
    prices = pd.to_numeric(enriched.get('decimal_price', pd.Series(dtype=float)), errors='coerce').dropna()
    probs = pd.to_numeric(enriched.get('model_probability', pd.Series(dtype=float)), errors='coerce').dropna()
    probs = probs.where(probs <= 1.0, probs / 100.0)
    edges = pd.to_numeric(enriched.get('model_edge', pd.Series(dtype=float)), errors='coerce').dropna()
    proof_status = enriched.get('proof_status', pd.Series(dtype=str)).astype(str)
    return {
        'locked_picks': int(len(enriched)),
        'resolved_picks': resolved,
        'wins': wins,
        'losses': losses,
        'pushes': pushes,
        'hit_rate': None if resolved == 0 else round(wins / resolved, 6),
        'total_staked_units': round(staked_resolved, 4),
        'profit_units': round(profit_total, 4),
        'roi': None if staked_resolved <= 0 else round(profit_total / staked_resolved, 6),
        'avg_decimal_price': None if prices.empty else round(float(prices.mean()), 4),
        'avg_model_probability': None if probs.empty else round(float(probs.mean()), 6),
        'avg_edge': None if edges.empty else round(float(edges.mean()), 6),
        'valid_before_start': int(proof_status.eq('locked_before_start').sum()),
    }


def performance_by_group(frame: pd.DataFrame | list[dict[str, Any]], group_col: str = 'sport') -> pd.DataFrame:
    enriched = update_profit_columns(frame)
    if enriched.empty or group_col not in enriched.columns:
        return pd.DataFrame()
    rows = []
    for value, group in enriched.groupby(group_col, dropna=False):
        summary = summarize_locked_picks(group)
        summary[group_col] = value
        rows.append(summary)
    out = pd.DataFrame(rows)
    ordered = [group_col, 'locked_picks', 'resolved_picks', 'wins', 'losses', 'hit_rate', 'profit_units', 'roi', 'avg_decimal_price', 'avg_edge']
    return out[[col for col in ordered if col in out.columns]]


def public_confidence(row: Mapping[str, Any]) -> str:
    if _watch_only(row) or is_research_or_learning(row) or _value_blockers(row) or tier_cap(row, max_units=1) <= 0:
        return 'Watch'
    return _eligible_confidence(row)


def _eligible_confidence(row: Mapping[str, Any]) -> str:
    tier = safe_text(row.get('volume_tier')).lower()
    decision = (safe_text(row.get('agent_decision')) or safe_text(row.get('decision'))).lower()
    edge = model_edge(row)
    score = _safe_float(row.get('agent_score')) or 0.0
    robust_ev = robust_expected_value(row)
    if tier.startswith('a_') and robust_ev is not None and robust_ev >= 0.015:
        return 'Strict Ultra 80'
    if decision == 'play_strong' and edge is not None and edge >= 0.075 and score >= 75 and (robust_ev is None or robust_ev > 0):
        return 'Premium'
    if decision in {'play_strong', 'play_small'} and edge is not None and edge >= 0.035 and (robust_ev is None or robust_ev > 0):
        return 'Qualified'
    return 'Watch'


def public_reason(row: Mapping[str, Any]) -> str:
    parts: list[str] = []
    edge = model_edge(row)
    ev = expected_value(row)
    robust_ev = robust_expected_value(row)
    if edge is not None:
        parts.append(f'model edge {edge * 100:.1f}%')
    if ev is not None:
        parts.append(f'EV {ev * 100:.1f}%')
    if robust_ev is not None:
        parts.append(f'robust EV {robust_ev * 100:.1f}%')
    book = bookmaker_or_source(row)
    if book:
        parts.append(f'price/source: {book}')
    decision = safe_text(row.get('agent_decision')) or safe_text(row.get('decision'))
    if decision:
        parts.append(decision.replace('_', ' '))
    blockers = safe_text(row.get('lock_blockers'))
    if blockers:
        parts.append(f'blocked: {blockers}')
    return '; '.join(parts) or 'qualified by model review'


def client_view(frame: pd.DataFrame | list[dict[str, Any]], *, public_only: bool = True) -> pd.DataFrame:
    if public_only:
        raw = update_profit_columns(frame)
        columns = PUBLIC_COLUMNS
    else:
        # Do not deduplicate proof IDs, infer a grade, or overwrite conflicting
        # settlement fields in an audit export. The reviewer needs each input.
        raw = pd.DataFrame(frame)
        rows = raw.to_dict(orient='records')
        for item in rows:
            _refresh_value_columns(item)
            if not safe_text(item.get('profit_units')) and safe_text(item.get('stake_units')):
                item['profit_units'] = profit_units(item)
        raw = pd.DataFrame(rows)
        columns = PRIVATE_COLUMNS + [key for key in PRIVATE_AUDIT_FIELDS if key in raw and key not in PRIVATE_COLUMNS]
    if raw.empty:
        return pd.DataFrame()
    return raw.reindex(columns=columns, fill_value='')


def daily_report(frame: pd.DataFrame | list[dict[str, Any]], *, language: str = 'English', public_only: bool = True, max_picks: int = 8) -> str:
    view = client_view(frame, public_only=public_only)
    if view.empty:
        return 'No qualified locked picks are available.' if language != 'Español' else 'No hay picks bloqueados calificados disponibles.'
    view = view.head(max_picks)
    summary = summarize_locked_picks(frame)
    spanish = language == 'Español'
    lines = []
    if spanish:
        lines.append('Reporte de Picks Bloqueados')
        lines.append(f"Picks bloqueados: {summary['locked_picks']} | Resueltos: {summary['resolved_picks']} | Récord: {summary['wins']}-{summary['losses']}")
        roi = summary['roi']
        lines.append(f"ROI: {'pendiente' if roi is None else f'{roi * 100:.1f}%'} | Unidades: {summary['profit_units']}")
        lines.append('')
        for _, row in view.iterrows():
            lines.append(f"• {safe_text(row.get('event'))} — {safe_text(row.get('prediction'))} @ {safe_text(row.get('decimal_price'))} ({safe_text(row.get('public_confidence'))})")
            reason = safe_text(row.get('public_reason'))
            if reason:
                lines.append(f"  Razón: {reason}")
            proof = safe_text(row.get('proof_id'))
            if proof:
                lines.append(f"  Proof ID: {proof}")
    else:
        lines.append('Locked Picks Report')
        lines.append(f"Locked picks: {summary['locked_picks']} | Resolved: {summary['resolved_picks']} | Record: {summary['wins']}-{summary['losses']}")
        roi = summary['roi']
        lines.append(f"ROI: {'pending' if roi is None else f'{roi * 100:.1f}%'} | Units: {summary['profit_units']}")
        lines.append('')
        for _, row in view.iterrows():
            lines.append(f"• {safe_text(row.get('event'))} — {safe_text(row.get('prediction'))} @ {safe_text(row.get('decimal_price'))} ({safe_text(row.get('public_confidence'))})")
            reason = safe_text(row.get('public_reason'))
            if reason:
                lines.append(f"  Reason: {reason}")
            proof = safe_text(row.get('proof_id'))
            if proof:
                lines.append(f"  Proof ID: {proof}")
    return '\n'.join(lines)
