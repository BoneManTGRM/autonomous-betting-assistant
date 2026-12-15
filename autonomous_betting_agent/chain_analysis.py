"""Chronological, flat one-unit paper sequences. No ticket, rollover or order.

A step is reached only after every predecessor wins and settles. Model inputs
for later steps are conditional on those wins. Current prices are scenarios,
never a commitment. No data from a settlement is copied into a forecast.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import csv
from html import escape
from io import StringIO
import hashlib
import json
import math
import re
from typing import Any, Iterable, Mapping

from .chain_notes import detect_correlation_warning
from .market_quote import PRICE_TIMES, START_FIELDS, number, probability, utc_time
from .report_public_quality import first_value
from .report_verification_gate import VERIFIED_BUYER_PICK, classify_report_row
from .row_normalizer import safe_text
from .security import escape_csv_formula_value, redact_secret_text

VERSION = "sequential-paper-v1"
Row = Mapping[str, Any]


def _start(row: Row) -> datetime | None:
    return utc_time(first_value(row, *START_FIELDS))


def _ordered(rows: Iterable[Row]) -> list[Row]:
    from .parlay_engine import selection_key
    last = datetime.max.replace(tzinfo=timezone.utc)
    return sorted(rows, key=lambda r: (_start(r) or last, selection_key(r)))


def _digest(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def chain_plan(rows: Iterable[Row], *, now: datetime | None = None) -> dict[str, Any]:
    """Freeze ordered identities before step one. This digest is not a trusted clock."""
    from .parlay_engine import selection_key
    clock = now or datetime.now(timezone.utc)
    ordered = _ordered(rows)
    if (clock.tzinfo is None or len(ordered) < 2 or
            any(not _start(r) or _start(r) <= clock for r in ordered)):
        raise ValueError("Require at least two future events and a timezone-aware clock")
    payload = {"version": VERSION, "planned_at_utc": clock.isoformat(),
               "steps": [(selection_key(r), _start(r).isoformat()) for r in ordered]}
    return dict(payload, plan_id=_digest(payload))


def step_digest(row: Row) -> str:
    """Bind a final receipt to a particular pre-event decision, book and price."""
    from .parlay_engine import decimal_price, model_probability, selection_key
    return _digest([
        VERSION, selection_key(row), first_value(row, *START_FIELDS),
        first_value(row, "sportsbook", "bookmaker", "book"), decimal_price(row),
        first_value(row, *PRICE_TIMES), model_probability(row),
        first_value(row, "prediction_timestamp", "predicted_at_utc"),
        safe_text(row.get("decision_at_utc")), safe_text(row.get("prediction_id")),
        safe_text(row.get("conditional_model_version")), safe_text(row.get("conditional_probability")),
        safe_text(row.get("independence_basis")), safe_text(row.get("conditional_on")),
    ])


def _conditional(row: Row, previous: list[str], marginal: float | None,
                 dependent: bool) -> tuple[float | None, str]:
    if not previous:
        return marginal, "marginal"
    if (row.get("conditional_model_validated") is True and
            safe_text(row.get("conditional_model_version")) and
            isinstance(row.get("conditional_on"), list) and row["conditional_on"] == previous):
        return probability(row.get("conditional_probability")), "conditional"
    # Entering a scenario is not verification. It can never unlock a later
    # decision or serve as historical evidence.
    basis = safe_text(row.get("independence_basis")).casefold()
    if (not dependent and basis not in {"", "?", "-", "no", "unknown", "none", "false", "desconocido",
                                         "desconocida", "sin datos", "sin evidencia"} and
            not safe_text(row.get("conditional_probability"))):
        if row.get("independence_scenario") is True:
            return marginal, "assumed"
        if row.get("independence_confirmed") is True:
            return marginal, "independent"
    return None, "unknown"


def _interval(row: Row, p: float | None, model: str) -> tuple[float, float] | None:
    # These are joint scenario bounds, not a claim of simultaneous confidence.
    prefix = "conditional_probability" if model == "conditional" else "probability"
    lo, hi = (number(row.get(prefix + suffix)) for suffix in ("_lower", "_upper"))
    if p is not None and lo is not None and hi is not None and 0 <= lo <= p <= hi <= 1:
        return lo, hi
    return None


def _receipt(row: Row, result: Row, clock: datetime) -> tuple[datetime | None, str]:
    """Only accept an unambiguous reconciled result for this exact decision."""
    settled = utc_time(result.get("settled_at_utc"))
    grade = safe_text(result.get("grade")).upper()
    if (not settled or not _start(row) or not _start(row) < settled <= clock or
            result.get("step_digest") != step_digest(row) or
            not safe_text(row.get("prediction_id")) or
            result.get("independently_verified") is not True or
            result.get("settlement_method") != "provider" or
            not safe_text(result.get("result_source_name")) or
            safe_text(result.get("manual_grade")) or
            any(safe_text(result.get(k)).upper() not in ("", grade) for k in ("result", "result_status")) or
            grade not in {"WIN", "LOSS", "PUSH", "VOID", "CANCELLED"}):
        return None, ""
    return settled, grade


def analyze_chain(rows: Iterable[Row], *, now: datetime | None = None,
                  settlements: Iterable[Row] = ()) -> dict[str, Any]:
    """Re-evaluate an explicit sequence. Never infer a chain from a ledger of singles.

    Rows carry expected_settlement_utc for scheduling only. For replay, pass
    original rows with decision_at_utc, prediction_id and prediction_timestamp,
    plus the latest reconciled settlement per resolved step. An estimate never
    unlocks another step. Only the first unresolved step can be reviewed.
    """
    from .parlay_engine import decimal_price, event_key, model_probability, participants, selection_key
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        raise ValueError("Timezone-aware chain review time required")
    ordered = _ordered(rows)
    reasons = [] if len(ordered) >= 2 else ["need_two_steps"]
    receipts = {}
    for result in settlements:
        key = safe_text(result.get("prediction_id"))
        if not key or key in receipts:
            reasons.append("conflicting_receipt")
        receipts[key] = result
    ids = [safe_text(r.get("prediction_id")) for r in ordered]
    if len(set(filter(None, ids))) != sum(bool(k) for k in ids):
        reasons.append("repeat_prediction")
    events, names, seen_participants = set(), set(), set()
    keys, steps = [], []
    prior_dependency = False
    survival, bounds = 1.0, (1.0, 1.0)
    chain_ev = singles_ev = 0.0
    previous_settlement = previous_end = None
    stopped = False
    resolved = 0
    profit = 0.0

    for i, row in enumerate(ordered):
        issues = []
        start, event = _start(row), event_key(row)
        if not start:
            issues.append("missing_start")
        name = first_value(row, "event", "event_name", "matchup").casefold()
        provider_id = first_value(row, "provider_event_id", "manual_event_id", "game_id").casefold()
        if not event or event in events or provider_id in events or name and name in names:
            issues.append("repeat_event")
        events.add(event)
        if provider_id:
            events.add(provider_id)
        names.add(name)
        if i and not previous_end:
            issues.append("missing_settlement_window")
        elif i and start and previous_end >= start:
            issues.append("overlap")

        result = receipts.pop(ids[i], None) if ids[i] else None
        # A stopped chain cannot acquire new exposure, and later expired offers
        # must not turn a realized loss into an exclusion.
        if stopped and not result:
            steps.append({
                "event": first_value(row, "event", "event_name", "matchup") or event,
                "selection": first_value(row, "selection", "pick", "prediction"),
                "market": None, "book": None, "start_utc": start.isoformat() if start else None,
                "price": None, "probability": None, "single_ev": None, "model": "unreached",
                "conditional_probability": None, "survival_probability": None,
                "survival_bounds": None, "verified": False, "review_current": False,
                "grade": "", "reasons": ["stopped"],
            })
            continue
        recorded = utc_time(row.get("decision_at_utc"))
        decision = recorded if result else clock
        checked = classify_report_row(row, now=decision or clock)
        verified = checked["report_verification_class"] == VERIFIED_BUYER_PICK
        if not verified:
            issues.append("single_rejected")
        settled, grade = _receipt(row, result, clock) if result else (None, "")
        predicted = utc_time(first_value(row, "prediction_timestamp", "predicted_at_utc"))
        quote = utc_time(first_value(row, *PRICE_TIMES))
        # An idle-tab refresh must not launder a backdated decision, a
        # future forecast or two contradictory forecast timestamps.
        if safe_text(row.get("decision_at_utc")) and (
                not recorded or recorded > clock or (quote and quote > recorded)):
            issues.append("invalid_chronology")
        for key in ("prediction_timestamp", "predicted_at_utc"):
            if safe_text(row.get(key)) and (
                    not predicted or utc_time(row[key]) != predicted or predicted > (recorded or clock)):
                issues.append("refresh_required")
                break
        if result and (not settled or stopped or i != resolved or not predicted or
                       not decision or not start or not predicted <= decision < start):
            issues.append("invalid_receipt")
        if i and previous_settlement and (
                not decision or not predicted or not quote or
                not previous_settlement < predicted <= decision or
                not previous_settlement < quote <= decision):
            issues.append("refresh_required")
        expected_end = utc_time(row.get("expected_settlement_utc"))
        if not settled and safe_text(row.get("expected_settlement_utc")) and (
                not start or not expected_end or expected_end <= start):
            issues.append("invalid_settlement_window")
            expected_end = None
        previous_end = settled or expected_end
        previous_settlement = settled

        p, price = model_probability(row), decimal_price(row)
        flagged = bool(detect_correlation_warning(row) or safe_text(row.get("dependency_group")))
        current = participants(row)
        dependent = flagged or prior_dependency or bool(seen_participants & current)
        seen_participants.update(current)
        prior_dependency |= flagged
        q, model = _conditional(row, keys, p, dependent)
        if model == "assumed" and (result or resolved):
            issues.append("unknown_dependence")
        keys.append(selection_key(row))
        single_ev = p * price - 1 if p is not None and price else None
        singles_ev = singles_ev + single_ev if singles_ev is not None and single_ev is not None else None
        if not p or not price or (verified and (p != checked["model_probability"] or
                                               price != checked["verified_price"])):
            issues.append("missing_forecast")
        if i and not q:
            issues.append("unknown_dependence")
        elif q and price and q * price <= 1:
            issues.append("nonpositive_conditional_ev")
        # A conditional model must be consistent with the marginal probability.
        if not resolved and p and q and survival is not None and (
                survival * q > p + 1e-12 or survival * q < survival + p - 1 - 1e-12):
            issues.append("incoherent_model")
        if issues or survival is None:
            survival = bounds = chain_ev = None
        elif result:
            # Never reconstruct the ex-ante probability using later forecasts.
            # Remaining risk starts at the first unresolved decision.
            survival, bounds, chain_ev, singles_ev = 1.0, (1.0, 1.0), 0.0, 0.0
        else:
            # P(reach i) * E[profit_i | reach i]. No compounding.
            chain_ev += survival * (q * price - 1)
            survival *= q
            interval = _interval(row, q, model)
            bounds = (bounds[0] * interval[0], bounds[1] * interval[1]) if interval and bounds else None

        review = not reasons and not issues and not stopped and not result and i == resolved
        if grade and not issues and not reasons:
            resolved += 1
            profit += price - 1 if grade == "WIN" else -1 if grade == "LOSS" else 0
            stopped = grade != "WIN"
        reasons.extend(issues)
        steps.append({
            "event": first_value(row, "event", "event_name", "matchup") or event,
            "selection": first_value(row, "selection", "pick", "prediction"),
            "market": checked.get("verified_market_label"), "book": checked.get("book"),
            "start_utc": start.isoformat() if start else None,
            "settlement_estimate_utc": expected_end.isoformat() if expected_end else None,
            "quote_time_utc": quote.isoformat() if quote else None,
            "quote_expiry_utc": checked.get("expires_at_utc") if verified else None,
            "quote_status": checked["timestamp_status"],
            "manual_price": checked["manual_verified_input"],
            "price": price, "probability": p, "single_ev": single_ev,
            "conditional_probability": q, "model": model, "survival_probability": None if result else survival,
            "survival_bounds": None if result else bounds, "verified": verified,
            "review_current": review,
            "grade": grade if not issues else "", "reasons": issues,
        })

    if receipts:
        reasons.append("invalid_receipt")
    if reasons or any(step["model"] == "assumed" for step in steps):
        for step in steps:
            step["review_current"] = False
    if reasons:
        survival = bounds = chain_ev = None
    if stopped or resolved == len(ordered):
        survival = bounds = chain_ev = singles_ev = None
    weakest = removed = None
    if survival is not None:
        weakest = min(range(resolved, len(steps)), key=lambda j: steps[j]["conditional_probability"]) + 1
        if all(s["model"] != "conditional" for s in steps[resolved:]):
            removed = math.prod(s["probability"] for j, s in enumerate(steps, 1) if j > resolved and j != weakest)
    status = ("NO BET" if reasons else "STOP" if stopped else
              "COMPLETE" if resolved == len(ordered) else "RESEARCH")
    return {
        "version": VERSION, "status": status, "actionable": False,
        "reasons": list(dict.fromkeys(reasons)), "steps": steps, "weakest_leg": weakest,
        "survival_probability": survival, "survival_bounds": bounds,
        "failure_probability": 1 - survival if survival is not None else None,
        "survival_without_weakest": removed, "chain_expected_profit_units": chain_ev,
        "singles_expected_profit_units": singles_ev if not reasons else None,
        "potential_drawdown_units": 1.0 if survival is not None else None,
        "resolved_steps": resolved, "realized_profit_units": profit if resolved and not reasons else None,
    }


_REASONS = {
    "need_two_steps": ("Two scheduled steps required", "Se requieren dos pasos programados"),
    "conflicting_receipt": ("Conflicting results", "Resultados contradictorios"),
    "repeat_prediction": ("Duplicate forecast", "Pronóstico duplicado"),
    "invalid_chronology": ("Inconsistent decision time", "Hora de decisión inconsistente"),
    "invalid_settlement_window": ("Invalid settlement time", "Hora de liquidación inválida"),
    "missing_start": ("Missing start time", "Falta la hora de inicio"),
    "repeat_event": ("Unknown or repeated event", "Evento desconocido o repetido"),
    "missing_settlement_window": ("Settlement time unknown", "Falta la hora de liquidación"),
    "overlap": ("Overlapping events", "Eventos traslapados"),
    "single_rejected": ("Unverified or rejected leg", "Selección sin verificar o rechazada"),
    "invalid_receipt": ("Settlement mismatch", "Liquidación inconsistente"),
    "refresh_required": ("Update price and forecast after settlement", "Actualizar momio y pronóstico al liquidarse"),
    "missing_forecast": ("Missing probability or price", "Falta probabilidad o momio"),
    "unknown_dependence": ("Dependence unresolved", "Dependencia sin validar"),
    "nonpositive_conditional_ev": ("Nonpositive conditional EV", "Valor esperado condicional no positivo"),
    "incoherent_model": ("Inconsistent conditional model", "Modelo condicional inconsistente"),
}


def chain_summary(rows: Iterable[Row], language: str = "en", *, now: datetime | None = None,
                  settlements: Iterable[Row] = ()) -> list[str]:
    """Bilingual plain text for an explicit, recipient-filtered sequence."""
    return _summary(analyze_chain(rows, now=now, settlements=settlements), language.lower().startswith("es"))


def _summary(review: Row, es: bool, *, detailed: bool = False) -> list[str]:
    from .subscriber_report import _probability
    status = review["status"]
    if es:
        status = {"NO BET": "SIN APUESTA", "STOP": "DETENER", "COMPLETE": "COMPLETA",
                  "RESEARCH": "SOLO INVESTIGACIÓN"}[status]
    reasons = [_REASONS[k][es] for k in review["reasons"]]
    lines = [" · ".join([status, *reasons])]
    if len(review["steps"]) < 2:
        return lines
    lines.append("Detener si no gana. Tras cada liquidación, verificar pronóstico y momio. Los momios pueden cambiar."
                 if es else "Stop on any non-win. Recheck forecast and price after each settlement. Prices can change.")
    p, failure = review["survival_probability"], review["failure_probability"]
    if review["resolved_steps"]:
        profit = review["realized_profit_units"]
        if profit is not None:
            lines.append((f"Resultado hasta ahora {profit:+.3f} u" if es else f"Realized so far {profit:+.3f} u"))
        if p is not None:
            lines.append("Pasos pendientes" if es else "Remaining steps")
    if p is not None:
        bounds = review["survival_bounds"]
        band = (f"{_probability(bounds[0])}–{_probability(bounds[1])}" if bounds else
                ("sin intervalo" if es else "interval unavailable"))
        lines.append((f"Sobrevivir {_probability(p)} ({band}) · Fallar {_probability(failure)}" if es else
                      f"Survival {_probability(p)} ({band}) · Failure {_probability(failure)}"))
        weak, removed = review["weakest_leg"], review["survival_without_weakest"]
        without = _probability(removed) if removed is not None else ("recalcular modelo" if es else "refit model")
        lines.append((f"Paso más débil {weak} · Sin ese paso {without}" if es else
                      f"Weakest step {weak} · Survival without it {without}"))
        chain = review["chain_expected_profit_units"]
        singles = review["singles_expected_profit_units"]
        lines.append((f"Escenario de 1 u por paso · VE de cadena {chain:+.3f} u · Directas {singles:+.3f} u · Caída máxima 1 u"
                      if es else
                      f"1 unit per step scenario · Chain EV {chain:+.3f} u · Singles {singles:+.3f} u · Max drawdown 1 u"))
    if detailed:
        lines.extend([
            ("Solo simulación. Los momios observados y la elegibilidad futura pueden cambiar. "
             "No hay liquidaciones confirmadas." if es else
             "Simulation only. Observed prices and future eligibility may change. No settlements are confirmed."),
            ("Los intervalos muestran escenarios con los límites proporcionados. Sin límites, la incertidumbre no se cuantifica."
             if es else "Ranges use supplied scenario bounds. Without bounds, uncertainty is unquantified."),
        ])
        if any(step["model"] == "assumed" for step in review["steps"]):
            lines.append("La independencia es un supuesto del usuario sin validación." if es else
                         "Independence is an unverified user assumption.")
    for index, step in enumerate(review["steps"], 1):
        label = step["market"] or step["selection"]
        if es:
            for term, translation in (("Moneyline", "Ganador"), ("Spread", "Hándicap"),
                                      ("Team Total", "Total del equipo"), ("Game Total", "Total del partido"),
                                      ("Player Prop", "Mercado de jugador"), ("Run Line", "Línea de carreras")):
                label = re.sub(rf"^{term}(?=:)", translation, label, flags=re.I)
            for side, text in (("Over", "Más de"), ("Under", "Menos de")):
                label = re.sub(rf"\b{side}(?= [+-]?\d)", text, label, flags=re.I)
        fields = [f"{index}. {step['event']}", step["start_utc"], label]
        if step["grade"]:
            translations = {"WIN": "Ganada", "LOSS": "Perdida", "VOID": "Anulada",
                            "PUSH": "Reembolso", "CANCELLED": "Cancelada"}
            fields.append(translations[step["grade"]] if es else step["grade"])
        if step["verified"] and step["price"] and step["probability"]:
            fields += [f"{step['book']} @ {step['price']}", f"P {_probability(step['probability'])}"]
            if step["conditional_probability"] is not None and index > 1:
                fields.append(("P si ganan los pasos previos " if es else "P given prior wins ")
                              + _probability(step['conditional_probability']))
        block = " · ".join(filter(None, fields))
        if detailed:
            block += "\n" + _step_details(step, es, show_math=p is not None)
        lines.append(block)
    return lines


def _step_details(step: Row, es: bool, *, show_math: bool) -> str:
    from .subscriber_report import _probability

    end = step["settlement_estimate_utc"] or ("sin estimación" if es else "unknown")
    timing = [("Liquidación estimada " if es else "Estimated settlement ") + end]
    if step["verified"]:
        source = (("Momio manual" if es else "Manual price") if step["manual_price"] else
                  ("Momio del proveedor" if es else "Provider price"))
        timing.extend([f"{source} {step['quote_time_utc']}",
                       ("Vence " if es else "Expires ") + step["quote_expiry_utc"]])
    elif step["quote_status"] in {"expired", "stale"}:
        timing.append("Momio vencido" if es else "Price expired")
    detail = [_REASONS[reason][es] for reason in step["reasons"]]
    if show_math:
        path = step["survival_probability"]
        band = step["survival_bounds"]
        detail.extend([
            ("VE de la directa " if es else "Single EV ") + f"{step['single_ev']:+.3f} u",
            ("Supervivencia acumulada " if es else "Cumulative survival ") + _probability(path),
        ])
        if band:
            detail.append(f"{_probability(band[0])}–{_probability(band[1])}")
    return "\n".join(filter(None, (" · ".join(timing), " · ".join(detail))))


def chain_scenario_export(rows: Iterable[Row], language: str, fmt: str = "txt", *,
                          now: datetime | None = None) -> str:
    """Recheck a selected scenario on each render or click, without session or file access."""
    es = language.lower().startswith("es")
    report = analyze_chain(rows, now=now)
    title = "ABA Signal Pro · " + ("Cadena secuencial" if es else "Sequential chain")
    blocks = [redact_secret_text(s) for s in _summary(report, es, detailed=True)]
    n = len(report["steps"]) if len(report["steps"]) >= 2 else 0
    overview, legs = (blocks[:-n], blocks[-n:]) if n else (blocks, [])
    if fmt == "txt":
        return "\n\n".join([title, "\n".join(overview), *legs])
    if fmt == "csv":
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(("Resumen", "Paso", "Selección", "Tiempos", "Análisis") if es else
                        ("Summary", "Step", "Selection", "Timing", "Analysis"))
        for index, leg in enumerate(legs or [""], 1):
            fields = leg.split("\n", 2)
            writer.writerow(["\n".join(overview), index if n else "",
                             *(escape_csv_formula_value(s) for s in (fields + ["", "", ""])[:3])])
        return output.getvalue()
    if fmt != "html":
        raise ValueError("Unsupported chain export format")
    locale = "es-MX" if es else "en"
    summary = "".join(f"<p>{escape(line)}</p>" for line in overview)
    cards = []
    for leg in legs:
        heading, _, details = leg.partition("\n")
        cards.append(f"<article><h2>{escape(heading)}</h2><p>{escape(details)}</p></article>")
    return f"""<!doctype html><html lang="{locale}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
body{{margin:2rem auto;max-width:52rem;padding:0 5%;font:1rem/1.55 system-ui,sans-serif;color:#172f47;overflow-wrap:anywhere}}
h1{{font-size:1.5rem}}h2{{font-size:1.05rem;margin:0}}p{{margin:.5rem 0;white-space:pre-line}}
section{{background:#eef6fc;padding:1rem;border-left:4px solid #016754}}
section p:first-child{{font-weight:700}}article{{padding:1.1rem 0;border-bottom:1px solid #afc6d7;break-inside:avoid}}
@media print{{body{{margin:0;padding:0;font-size:10pt}}article{{padding:.6rem 0}}}}
</style></head><body><h1>{title}</h1><section>{summary}</section>{''.join(cards)}</body></html>"""


def chain_performance(records: Iterable[Row], *, now: datetime | None = None) -> dict[str, Any]:
    """Describe explicitly planned paper sequences. Exclude all shared fixtures.

    Each record has the original plan, a rows array of step decisions, and
    settlements. Reconciled receipts and local digests are observations only.
    No chain is constructed by searching past outcomes.
    """
    from .parlay_engine import event_key
    clock = now or datetime.now(timezone.utc)
    records = list(records)

    def aliases(row):
        ids = {event_key(row), first_value(row, "provider_event_id", "manual_event_id").casefold()}
        name = first_value(row, "event", "event_name", "matchup").casefold()
        if name:
            ids.add((name, _start(row)))
        return ids - {""}

    counts = Counter(key for record in records for row in record["rows"] for key in aliases(row))
    exclusions = Counter()
    wins = losses = refunds = exposure = 0
    profit = 0.0
    for record in records:
        rows, plan = _ordered(record["rows"]), record["plan"]
        planned_at = utc_time(plan.get("planned_at_utc"))
        initial = utc_time(rows[0].get("decision_at_utc")) if rows else None
        if (len(rows) < 2 or not planned_at or not initial or not planned_at <= initial < clock or
                any(not _start(row) or _start(row) <= planned_at for row in rows) or
                _digest(plan) != _digest(chain_plan(rows, now=planned_at))):
            exclusions["invalid_plan"] += 1
            continue
        if any(counts[key] != 1 for row in rows for key in aliases(row)):
            exclusions["repeat_event"] += 1
            continue
        review = analyze_chain(rows, now=clock, settlements=record["settlements"])
        if review["status"] not in {"STOP", "COMPLETE"}:
            exclusions["unresolved_or_invalid"] += 1
            continue
        resolved = review["resolved_steps"]
        grade = review["steps"][resolved - 1]["grade"]
        exposure += resolved
        profit += review["realized_profit_units"]
        wins += grade == "WIN"
        losses += grade == "LOSS"
        refunds += grade not in ("WIN", "LOSS")
    return {
        "paper_only": True, "promotion_allowed": False, "total": len(records),
        "completed": wins, "lost": losses, "stopped_without_loss": refunds,
        "win_rate": wins / (wins + losses) if wins + losses else None,
        "staked_units": exposure, "profit_units": profit if exposure else None,
        "roi": profit / exposure if exposure else None, "exclusions": dict(exclusions),
    }
