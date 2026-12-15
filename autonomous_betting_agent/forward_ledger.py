"""Private, local observation journal. Never grants model or publication eligibility.

The scan population starts after provider normalization, before build filters. A local
clock and SHA256 detect accidental edits, not backdating by a database owner.
Streamlit hosts may discard local files. Retain private off-host copies.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import timedelta
import json
import math
from pathlib import Path
import sqlite3
from uuid import uuid4

from .build_info import ROOT, source_fingerprint
from .prediction_capture import _scalar
from .prospective_evidence import RESULTS, _canonical, _hash, _now, _time

SCHEMA = "aba-forward-v1"
PAPER_PLAN = "market-observation-plan-v1"
SCAN_FIELDS = (
    "event_id", "sport_key", "home_team", "away_team", "event_start_utc",
    "market_type", "line_point", "prediction", "decimal_price", "bookmaker",
    "price_timestamp", "baseline_timestamp", "baseline_probability", "prediction_timestamp",
    "model_probability_source", "baseline_components_json",
)


def default_path():
    # Deliberately outside the Git checkout and existing public ledger sync.
    return Path.home() / ".local" / "share" / "aba-signal-pro" / "forward.sqlite"


def _connect(path):
    path = Path(path) if path is not None else default_path()
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    con = sqlite3.connect(path, timeout=5)
    try:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS forecasts(
                id TEXT PRIMARY KEY, event_id TEXT, body TEXT NOT NULL, digest TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS by_event ON forecasts(event_id);
            -- Polling cursor only. Repeated identical finals do not revise evidence.
            CREATE TABLE IF NOT EXISTS provider_cursor(id TEXT PRIMARY KEY, last_seen TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS results(
                id TEXT NOT NULL, channel TEXT NOT NULL, seq INTEGER NOT NULL,
                body TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, PRIMARY KEY(id, channel, seq));
            -- REPLACE may bypass DELETE triggers when recursive_triggers is off.
            CREATE TRIGGER IF NOT EXISTS prevent_forecast_replacement BEFORE INSERT ON forecasts
                WHEN EXISTS(SELECT 1 FROM forecasts WHERE id=NEW.id OR rowid=NEW.rowid)
                BEGIN SELECT RAISE(ABORT, 'Duplicate forecast'); END;
            CREATE TRIGGER IF NOT EXISTS prevent_result_replacement BEFORE INSERT ON results
                WHEN EXISTS(SELECT 1 FROM results WHERE (id=NEW.id AND channel=NEW.channel AND seq=NEW.seq)
                    OR digest=NEW.digest OR rowid=NEW.rowid)
                BEGIN SELECT RAISE(ABORT, 'Duplicate receipt'); END;
        """)
        for table in ("forecasts", "results"):
            for action in ("UPDATE", "DELETE"):
                con.execute(f"""CREATE TRIGGER IF NOT EXISTS prevent_{table}_{action}
                    BEFORE {action} ON {table}
                    BEGIN SELECT RAISE(ABORT, 'Append-only journal'); END""")
        return con
    except Exception:
        con.close()
        raise


def _stamp(value):
    try:
        return _time(value, "timestamp")
    except ValueError:
        return None


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _prob(value):
    return _number(value) and 0 <= value <= 1


def _scan_value(key, value):
    if key == "baseline_components_json" and type(value) is str:
        # A full normalized multi-book consensus can exceed the free-text limit.
        if len(value.encode("utf-8")) > 256 * 1024:
            raise ValueError("Oversized baseline components")
        return value
    return _scalar(value)


def _issues(row, clock):
    issues = []
    if row.get("baseline_components_json") is not None:
        from .live_odds import baseline_issues
        issues.extend(baseline_issues(row, clock))
    start = _stamp(row["event_start_utc"])
    predicted = _stamp(row["prediction_timestamp"])
    if not start or start <= clock:
        issues.append("not_pre_event")
    if not predicted or predicted > clock:
        issues.append("invalid_prediction_time")
    for field in ("price_timestamp", "baseline_timestamp"):
        stamp = _stamp(row[field])
        if not stamp or not predicted or stamp > predicted or (clock - stamp).total_seconds() > 300:
            issues.append("missing_stale_or_future_" + field)
    if not all(isinstance(row[k], str) and row[k].strip()
               for k in ("event_id", "sport_key", "home_team", "away_team", "prediction", "bookmaker")):
        issues.append("missing_identity")
    if row["market_type"] not in ("h2h", "totals", "spreads") or (
            row["market_type"] != "h2h" and not _number(row["line_point"])):
        issues.append("unsupported_market_or_line")
    if not _number(row["decimal_price"]) or row["decimal_price"] <= 1:
        issues.append("invalid_odds")
    if not all(_prob(row[k]) for k in ("original_probability", "decision_probability", "baseline_probability")):
        issues.append("probability_unavailable")
    return issues


def _insert(con, body):
    digest = _hash(body)
    con.execute("INSERT INTO forecasts VALUES (?,?,?,?)",
                (body["prediction_id"], body.get("event_id"), _canonical(body), digest))
    return {**body, "sha256": digest}


def capture_scan(built, ranked, passed, *, route, limits, excluded=(), path=None, now=None):
    """Atomically persist every built selection, including duplicate observations and abstentions."""
    if route not in ("pro_predictor", "pro_predictor_volume"):
        raise ValueError("Unknown scan route")
    if (not built and not excluded) or any("prediction_timestamp" not in row or "event_start_utc" not in row for row in built):
        raise ValueError("Expected the original Pro Predictor scan schema")
    if len(built) != len(ranked) or {r["_capture_index"] for r in ranked} != set(range(len(built))):
        raise ValueError("Ranking lost the one-to-one scan identity")
    if (set(limits) != {"model_probability_clean", "model_market_edge", "scanner_strength_score", "agent_score"}
            or not all(_number(value) for value in limits.values())):
        raise ValueError("Missing filter settings")
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        clock = _now(now)
        batch = uuid4().hex
        observations = []
        for decision in ranked:
            index = decision["_capture_index"]
            source = built[index]
            row = {k: _scan_value(k, source.get(k)) for k in SCAN_FIELDS}
            if not isinstance(row["event_id"], str):
                row["event_id"] = None
            rejected = []
            if index not in passed:
                for key, minimum in limits.items():
                    value = decision.get(key)
                    if not _number(value) or value < minimum:
                        rejected.append("below_" + key)
                if not rejected:
                    rejected.append("profit_or_pattern_filter")
            # No independent model or production calibrator exists at this boundary.
            # Keep the pre-ranking value distinct from the adjusted display probability.
            row.update(
                schema=SCHEMA, build=source_fingerprint(ROOT), batch=batch, row_index=index, kind="straight", route=route,
                prediction_id=_hash([batch, index]), captured_at=clock.isoformat(),
                event_namespace="the_odds_api", market_id=_hash([row["market_type"], row["line_point"]]),
                selection_id=_hash([row["prediction"], row["line_point"]]),
                model_version="market-fusion-identity-v1", feature_version="pre-ranking-prices-v1",
                baseline_model_version="book-normalized-mean-v1",
                original_probability=_scalar(source.get("model_probability")),
                calibrated_probability=None, decision_probability=_scalar(decision.get("model_probability_clean")),
                filters=dict(limits), passed_filters=index in passed,
                decision="excluded" if rejected else "research",
                rejection_reasons=[*rejected, "independent_sports_analysis_required", "quote_unverified"],
                training_allowed=False, promotion_allowed=False, independently_verified=False,
            )
            row["quality_issues"] = _issues(row, clock)
            if row["market_type"] == "h2h" and row["baseline_components_json"] and not row["quality_issues"]:
                # Distinguish a quoted draw from two-way prices for the same game.
                selections = json.loads(row["baseline_components_json"])["selections"]
                row["market_sides"] = len(selections)
                row["market_id"] = _hash(["h2h", len(selections)])
            if "not_pre_event" in row["quality_issues"] or "invalid_prediction_time" in row["quality_issues"]:
                # Audit the exclusion without manufacturing a historical forecast.
                row.update(decision="excluded", original_probability=None, decision_probability=None,
                           baseline_probability=None)
            observations.append(_insert(con, row))
        # Record omissions separately, without manufacturing forecasts for them.
        for index, source in enumerate(excluded, start=len(built)):
            reason = source["reason"]
            if reason not in {"unsupported_sport", "event_date", "team_filter", "min_books",
                              "invalid_market", "no_market_outcomes"}:
                raise ValueError("Unknown exclusion")
            row = {k: _scan_value(k, source.get(k)) for k in SCAN_FIELDS}
            row.update(
                schema=SCHEMA, stage="pre_ranking_exclusion", build=source_fingerprint(ROOT),
                batch=batch, row_index=index, kind="straight", route=route,
                prediction_id=_hash([batch, index]), captured_at=clock.isoformat(),
                event_namespace="the_odds_api", market_id=_hash([row["market_type"], row["line_point"]]),
                selection_id=_hash([row["prediction"], row["line_point"]]),
                prediction_timestamp=None, original_probability=None, calibrated_probability=None,
                decision_probability=None, baseline_probability=None, model_probability_source=None,
                filters=dict(limits), passed_filters=False, decision="excluded",
                rejection_reasons=[reason], quality_issues=["unmodeled"],
                training_allowed=False, promotion_allowed=False, independently_verified=False,
            )
            observations.append(_insert(con, row))
        return observations


def _read(body, digest):
    record = json.loads(body)
    if _hash(record) != digest:
        raise ValueError("Forward ledger integrity failure")
    return {**record, "sha256": digest}


def _forecast(con, prediction_id):
    record = con.execute("SELECT body,digest FROM forecasts WHERE id=?", (prediction_id,)).fetchone()
    if not record:
        raise ValueError("Unknown prediction")
    forecast = _read(*record)
    if forecast["prediction_id"] != prediction_id:
        raise ValueError("Prediction identity mismatch")
    return forecast


def paper_leg_current(row, clock):
    if (row["kind"] != "straight" or row["decision"] != "research" or not row["passed_filters"]
            or row["quality_issues"] or not row.get("baseline_components_json")):
        return False
    from .live_odds import baseline_issues
    return (not baseline_issues(row, clock)
            and _time(row["captured_at"], "capture") <= clock < _time(row["event_start_utc"], "start")
            and all(timedelta(0) <= clock - _time(row[key], key) < timedelta(minutes=5)
                    for key in ("prediction_timestamp", "price_timestamp", "baseline_timestamp")))


def record_ticket(kind, prediction_ids, *, model_version, probability=None, price=None, path=None, now=None):
    """Link a simultaneous ticket or ordered chain to frozen observations before any leg starts."""
    if kind not in ("chain", "parlay") or len(prediction_ids) < 2 or len(set(prediction_ids)) != len(prediction_ids):
        raise ValueError("Distinct leg identities required")
    if probability is not None and not _prob(probability):
        raise ValueError("Invalid joint probability")
    if price is not None and (kind == "chain" or not _number(price) or price <= 1):
        raise ValueError("Only a parlay can have a ticket quote")
    if not isinstance(model_version, str) or not model_version.strip():
        raise ValueError("Missing model version")
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        clock = _now(now)
        legs = [_forecast(con, pid) for pid in prediction_ids]
        # Re-sample the clock after acquiring the write lock. A busy scanner
        # may have consumed the last seconds of the permitted price window.
        if model_version == PAPER_PLAN and (
                probability is not None or price is not None
                or any(not paper_leg_current(leg, clock) for leg in legs)
                or len({leg["batch"] for leg in legs}) != 1
                or len({leg["event_id"] for leg in legs}) != len(legs)
                or kind == "parlay" and len({leg["bookmaker"].casefold() for leg in legs}) != 1):
            raise ValueError("Invalid or expired paper plan")
        if any(leg["kind"] != "straight" or not leg.get("event_id")
               or not _prob(leg.get("original_probability")) or not _stamp(leg["event_start_utc"])
               or not _time(leg["captured_at"], "capture") <= clock < _stamp(leg["event_start_utc"]) for leg in legs):
            raise ValueError("Pre-event legs required")
        if len({(leg["event_id"], leg["market_id"], leg["selection_id"]) for leg in legs}) != len(legs):
            raise ValueError("Duplicate selection across captures")
        starts = [_stamp(leg["event_start_utc"]) for leg in legs]
        if kind == "chain" and (len({leg["event_id"] for leg in legs}) != len(legs)
                                or any(a >= b for a, b in zip(starts, starts[1:]))):
            raise ValueError("Invalid chain order")
        # One immutable forecast per group, including pre-migration tickets.
        # Reordering a parlay or retrying a request must not inflate exposure.
        for (pid,) in _ticket_ids(con):
            old = _forecast(con, pid)
            if old["kind"] == kind and set(old["leg_ids"]) == set(prediction_ids):
                if (old["model_version"] != model_version or old["original_probability"] != probability
                        or old["decimal_price"] != price):
                    raise ValueError("Conflicting ticket already recorded")
                return old
        if any(_history(con, leg, channel) for leg in legs for channel in ("provider", "manual")):
            raise ValueError("Leg already has a result or schedule change")
        return _insert(con, dict(
            schema=SCHEMA, prediction_id=uuid4().hex, kind=kind, captured_at=clock.isoformat(),
            event_start_utc=max(starts).isoformat(), leg_ids=list(prediction_ids),
            leg_digests=[leg["sha256"] for leg in legs], model_version=model_version,
            original_probability=probability, decimal_price=price, decision="research",
            training_allowed=False, promotion_allowed=False, independently_verified=False,
            rejection_reasons=["ticket_not_independently_verified"],
        ))


def _history(con, forecast, channel):
    pid = forecast["prediction_id"]
    previous = forecast["sha256"]
    revisions = []
    for seq, body, digest in con.execute(
            "SELECT seq,body,digest FROM results WHERE id=? AND channel=? ORDER BY seq", (pid, channel)):
        if type(seq) is not int or seq != len(revisions):
            raise ValueError("Broken settlement sequence")
        row = _read(body, digest)
        if row["prediction_id"] != pid or row["channel"] != channel or row["previous"] != previous:
            raise ValueError("Broken settlement history")
        revisions.append(row)
        previous = digest
    return revisions


def history(prediction_id, *, path=None):
    """Local audit access only. Never query by subscriber-supplied workspace name."""
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN")
        forecast = _forecast(con, prediction_id)
        result = {"forecast": forecast, **{c: _history(con, forecast, c) for c in ("manual", "provider")}}
        if forecast["kind"] == "chain":
            result["steps"] = _history(con, forecast, "steps")
            result["reassessments"] = []
            for step in result["steps"]:
                fresh = _forecast(con, step["fresh_prediction_id"])
                if fresh["sha256"] != step["fresh_digest"]:
                    raise ValueError("Changed reassessment reference")
                result["reassessments"].append(fresh)
        return result


def _append(con, forecast, grade, channel, previous, clock, *, source_hash=None, observed=None, result_hash=None):
    start = _stamp(forecast["event_start_utc"])
    captured = _stamp(forecast["captured_at"])
    valid_grade = grade in RESULTS or (channel == "provider" and grade == "pending")
    if not valid_grade or not start or not captured <= (observed or clock) <= clock or captured >= start:
        raise ValueError("Invalid result status or chronology")
    if grade not in ("postponed", "cancelled") and (observed or clock) <= start:
        raise ValueError("Outcome before event")
    return _revision(con, forecast, channel, previous, clock, grade=grade, result_sha256=result_hash,
                     source_sha256=source_hash, source_updated_at=observed.isoformat() if observed else None)


def _revision(con, forecast, channel, previous, clock, **fields):
    revisions = _history(con, forecast, channel)
    parent = revisions[-1] if revisions else forecast
    if parent["sha256"] != previous or _stamp(parent["captured_at"]) > clock:
        raise ValueError("Stale or ambiguous correction")
    pid = forecast["prediction_id"]
    body = dict(prediction_id=pid, channel=channel, previous=previous,
                captured_at=clock.isoformat(), independently_verified=False, **fields)
    digest = _hash(body)
    con.execute("INSERT INTO results VALUES (?,?,?,?,?)", (pid, channel, len(revisions), _canonical(body), digest))
    return digest


def manual_result(prediction_id, grade, *, previous, path=None, now=None):
    """Corrections must explicitly reference the previous revision in the manual channel."""
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        return _append(con, _forecast(con, prediction_id), grade, "manual", previous, _now(now))


def _score_grade(row, event):
    """Only grade unambiguous final full-game outcomes. Never guess draw or split-line rules."""
    home, away = row["home_team"], row["away_team"]
    if (home == away or not home or not away or event.get("home_team") != home
            or event.get("away_team") != away or event.get("sport_key") != row["sport_key"]
            or event["id"] != row["event_id"] or _stamp(event.get("commence_time")) != _stamp(row["event_start_utc"])):
        return None
    scores = event.get("scores")
    status = event.get("status")
    if status in ("cancelled", "canceled", "postponed", "void"):
        if event.get("completed") is not False or scores:
            return None
        return "cancelled" if status == "canceled" else status
    if status not in (None, "", "completed", "final"):
        return None
    if event.get("completed") is not True or not isinstance(scores, list) or len(scores) != 2:
        return None
    by_team = {}
    for score in scores:
        if not isinstance(score, dict) or score.get("name") not in (home, away):
            return None
        value = str(score.get("score"))
        if not value.isascii() or not value.isdigit() or len(value) > 6:
            return None
        by_team[score["name"]] = int(value)
    if len(by_team) != 2:
        return None
    market, pick, line = row["market_type"], row["prediction"], row["line_point"]
    if market == "h2h":
        if row.get("market_sides") == 3:
            if line is not None or pick not in (home, away, "Draw"):
                return None
            # A final after extra time or penalties is not a regulation result.
            # Leave unresolved unless the source explicitly identifies the period.
            if event.get("score_period") != "regulation":
                return "pending"
            winner = ("Draw" if by_team[home] == by_team[away] else max(by_team, key=by_team.get))
            return "win" if pick == winner else "loss"
        if line is not None or pick not in (home, away):
            return None
        if by_team[home] == by_team[away]:
            # A correction to a tie withdraws a prior binary result, without
            # inventing a two-way or three-way draw settlement convention.
            return "pending"
        margin = by_team[pick] - by_team[away if pick == home else home]
    elif not _number(line) or not float(line * 2).is_integer():
        return None
    elif market == "spreads" and pick in (home, away):
        margin = by_team[pick] + line - by_team[away if pick == home else home]
    elif market == "totals" and pick in ("Over", "Under"):
        margin = (sum(by_team.values()) - line) * (1 if pick == "Over" else -1)
    else:
        return None
    return "win" if margin > 0 else "loss" if margin < 0 else "push"


def reconcile_scores(payload, *, now=None, path=None):
    """Consume already-fetched Odds API finals. Never initiates a provider request.

    Provider receipts are observations, not independent attestations or betting P&L.
    Older or duplicate finals cannot overwrite newer corrections.
    """
    if not (Path(path) if path else default_path()).exists():
        return 0
    events = [e for e in payload if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"].strip()]
    counts = Counter(e["id"] for e in events)
    updated = 0
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        clock = _now(now)
        for event in events:
            observed = _stamp(event.get("last_update"))
            start = _stamp(event.get("commence_time"))
            if counts[event["id"]] != 1 or not observed or not start or observed > clock:
                continue
            for (pid,) in con.execute("SELECT id FROM forecasts WHERE event_id=?", (event["id"],)):
                forecast = _forecast(con, pid)
                if forecast.get("stage") == "pre_ranking_exclusion":
                    continue
                grade = _score_grade(forecast, event)
                if grade is None or _stamp(forecast["captured_at"]) > observed:
                    continue
                if grade not in ("postponed", "cancelled") and observed <= start:
                    continue
                if _stamp(forecast["captured_at"]) >= start:
                    continue
                revisions = _history(con, forecast, "provider")
                parent = revisions[-1] if revisions else forecast
                if revisions and _stamp(parent["source_updated_at"]) >= observed:
                    continue
                latest = con.execute("SELECT last_seen FROM provider_cursor WHERE id=?", (pid,)).fetchone()
                if latest and _stamp(latest[0]) >= observed:
                    continue
                con.execute("""INSERT INTO provider_cursor(id,last_seen) VALUES (?,?)
                    ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen""", (pid, observed.isoformat()))
                if grade == "pending" and not revisions:
                    # An ambiguous result still retires older source updates.
                    continue
                # Ignore transport metadata and score ordering. A changed final score
                # is a real revision even when a particular selection still wins.
                scores = sorted((s["name"], int(s["score"])) for s in event.get("scores") or [])
                result_hash = _hash([forecast["sha256"], grade, scores])
                if parent.get("result_sha256") == result_hash:
                    continue
                _append(con, forecast, grade, "provider", parent["sha256"], clock,
                        source_hash=_hash(event), observed=observed, result_hash=result_hash)
                updated += 1
        # Reuse this transaction so incomplete corrections never become visible.
        _reconcile_tickets(con, clock)
    return updated


def _ticket_ids(con):
    return con.execute("""
        SELECT id FROM forecasts WHERE event_id IS NULL
        AND json_extract(body,'$.kind') IN ('chain', 'parlay')
    """)


def _ticket_legs(con, ticket):
    legs = [_forecast(con, pid) for pid in ticket["leg_ids"]]
    if ([leg["sha256"] for leg in legs] != ticket["leg_digests"]
            or any(leg["kind"] != "straight" for leg in legs)):
        raise ValueError("Changed ticket references")
    return legs


def _provider_leg(con, leg, clock):
    """One current provider revision, never an owner grade or an inferred payout."""
    history = _history(con, leg, "provider")
    if not history:
        return None
    row = history[-1]
    observed = _stamp(row["source_updated_at"])
    if (not observed or not row.get("source_sha256")
            or not observed <= _stamp(row["captured_at"]) <= clock):
        raise ValueError("Invalid provider chronology")
    return row


def _parlay_result(grades):
    # A binary joint observation is distinct from a book's payout. Reduced
    # tickets and split stakes require explicit settlement rules and repricing.
    if "postponed" in grades:
        return "postponed", "await_rescheduling"
    if "pending" in grades:
        return "pending", "await_all_legs"
    if set(grades) <= {"win", "loss"}:
        return ("loss" if "loss" in grades else "win"), "binary_joint_outcome"
    if len(set(grades)) == 1 and grades[0] in {"cancelled", "void", "push"}:
        return grades[0], "no_binary_outcome"
    return "unresolved", "sportsbook_settlement_rules_required"


def _ticket_state(con, ticket, clock):
    """Replay only reachable chain steps. A later correction invalidates
    confirmations bound to a different sequence of winning receipts.
    """
    legs = _ticket_legs(con, ticket)
    chain = ticket["kind"] == "chain"
    steps = _history(con, ticket, "steps") if chain else []
    evidence = []
    for index, leg in enumerate(legs):
        step = None
        if chain and index:
            prefix = _hash(evidence)
            step = next((s for s in steps if s["step_index"] == index and s["bound_to"] == prefix), None)
            if step is None:
                if clock >= _stamp(leg["event_start_utc"]):
                    return "abstained", "no_timely_reassessment", evidence
                return "pending", "fresh_reassessment_required", evidence
            leg = _forecast(con, step["fresh_prediction_id"])
            if step["fresh_digest"] != leg["sha256"] or _stamp(step["captured_at"]) > clock:
                raise ValueError("Invalid chain confirmation")
        if leg["quality_issues"]:
            return "unresolved", "invalid_leg_evidence", evidence
        receipt = _provider_leg(con, leg, clock)
        grade = receipt["grade"] if receipt else "pending"
        evidence.append(dict(prediction_id=leg["prediction_id"], grade=grade,
                             receipt_sha256=receipt["sha256"] if receipt else None,
                             step_sha256=step["sha256"] if step else None))
        if chain and grade != "win":
            if grade == "pending":
                if index + 1 < len(legs) and clock >= _stamp(legs[index + 1]["event_start_utc"]):
                    return "abstained", "prior_settlement_missing", evidence
                return grade, "await_step_result", evidence
            if grade in ("half_win", "half_loss"):
                return "unresolved", "partial_step", evidence
            return grade, "stopped_at_non_win", evidence
    if chain:
        return "win", "all_reassessed_steps_won", evidence
    return (*_parlay_result([item["grade"] for item in evidence]), evidence)


def confirm_chain_step(ticket_id, fresh_prediction_id, *, path=None, now=None):
    """Bind a new decision to a chain before its next start. Never place a wager."""
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        clock = _now(now)
        ticket = _forecast(con, ticket_id)
        if ticket["kind"] != "chain":
            raise ValueError("Expected a chain")
        steps = _history(con, ticket, "steps")
        _, reason, evidence = _ticket_state(con, ticket, clock)
        for step in steps:
            if step["fresh_prediction_id"] == fresh_prediction_id:
                if not any(r["step_sha256"] == step["sha256"] for r in evidence):
                    raise ValueError("Superseded step")
                return step
        if reason != "fresh_reassessment_required":
            raise ValueError("No chain step eligible for reassessment")
        index = len(evidence)
        planned = _forecast(con, ticket["leg_ids"][index])
        fresh = _forecast(con, fresh_prediction_id)
        identity = ("event_namespace", "event_id", "event_start_utc", "home_team", "away_team",
                    "sport_key", "market_id", "selection_id", "bookmaker")
        if (fresh["kind"] != "straight" or any(fresh[k] != planned[k] for k in identity)
                or not fresh["passed_filters"] or fresh["quality_issues"] or _issues(fresh, clock)
                or _history(con, fresh, "provider") or _history(con, fresh, "manual")):
            raise ValueError("Fresh eligible capture for the exact planned selection required")
        prior = _forecast(con, evidence[-1]["prediction_id"])
        settled = _stamp(_provider_leg(con, prior, clock)["captured_at"])
        if (not settled < _stamp(fresh["prediction_timestamp"]) <= _stamp(fresh["captured_at"]) <= clock
                or not settled < _stamp(fresh["price_timestamp"])
                or not settled < _stamp(fresh["baseline_timestamp"])
                or (fresh.get("baseline_components_json") and any(
                    _stamp(book["price_timestamp"]) <= settled
                    for book in json.loads(fresh["baseline_components_json"])["books"]))):
            raise ValueError("Quote, baseline and prediction must follow provider settlement")
        previous = steps[-1] if steps else ticket
        _revision(con, ticket, "steps", previous["sha256"], clock, step_index=index,
                  bound_to=_hash(evidence), fresh_prediction_id=fresh_prediction_id,
                  fresh_digest=fresh["sha256"])
        _reconcile_ticket(con, ticket, clock)
        return _history(con, ticket, "steps")[-1]


def _reconcile_ticket(con, ticket, clock):
    grade, reason, evidence = _ticket_state(con, ticket, clock)
    revisions = _history(con, ticket, "provider")
    parent = revisions[-1] if revisions else ticket
    digest = _hash([ticket["sha256"], grade, reason, evidence])
    if parent.get("source_sha256") == digest:
        return 0
    if grade == "pending" and not revisions and not any(r["receipt_sha256"] for r in evidence):
        return 0
    _revision(con, ticket, "provider", parent["sha256"], clock,
              grade=grade, reason=reason, leg_receipts=evidence, source_sha256=digest,
              settlement_method="derived_research", training_allowed=False, promotion_allowed=False)
    return 1


def _reconcile_tickets(con, clock):
    return sum(_reconcile_ticket(con, _forecast(con, pid), clock) for (pid,) in _ticket_ids(con))


def reconcile_tickets(*, path=None, now=None):
    """Append changed research observations only, returning their count."""
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        return _reconcile_tickets(con, _now(now))


def observation_summary(*, path=None):
    """Local-only counts. Fix one representative per event before inspecting results.

    All scan rows, including filter exclusions, contribute to coverage. A ticket
    sharing any event with an earlier ticket of its kind is a repeated exposure.
    Counts for different kinds and channels must never be pooled.
    """
    report = {kind: dict(observations=0, filter_exclusions=0, invalid=0, overlaps=0,
                         unique_observations=0, manual=Counter(), provider=Counter())
              for kind in ("straight", "chain", "parlay")}
    seen = {kind: set() for kind in report}
    with closing(_connect(path)) as con, con:
        con.execute("BEGIN")
        # SQLite rowid breaks ties across batches. Within a scan use provider
        # build order, never the ranker's preference or later settlement status.
        rows = con.execute("""
            SELECT id FROM forecasts ORDER BY json_extract(body,'$.captured_at'),
                json_extract(body,'$.row_index'), rowid
        """)
        for (pid,) in rows:
            forecast = _forecast(con, pid)
            key = forecast["kind"]
            group = report[key]
            group["observations"] += 1
            if forecast.get("passed_filters") is False:
                group["filter_exclusions"] += 1
            if key == "straight":
                legs = [forecast]
            else:
                legs = _ticket_legs(con, forecast)
            if any(leg["quality_issues"] for leg in legs):
                group["invalid"] += 1
                continue
            events = {leg["event_id"] for leg in legs}
            if seen[key].intersection(events):
                group["overlaps"] += 1
                continue
            seen[key].update(events)
            group["unique_observations"] += 1
            for channel in ("manual", "provider"):
                revisions = _history(con, forecast, channel)
                group[channel][revisions[-1]["grade"] if revisions else "pending"] += 1
    return {"kinds": report, "independently_verified": False, "training_allowed": False,
            "promotion_allowed": False, "scope": "research_observations_including_filter_exclusions"}


if __name__ == "__main__":
    print(json.dumps(observation_summary(), indent=2))
