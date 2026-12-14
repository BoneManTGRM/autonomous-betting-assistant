"""Private, local observation journal. Never grants model or publication eligibility.

The scan population starts after provider normalization and build filters. A local
clock and SHA256 detect accidental edits, not backdating by a database owner.
Streamlit hosts may discard local files. Retain private off-host copies.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
from uuid import uuid4

from .build_info import ROOT, source_fingerprint
from .prediction_capture import _scalar
from .prospective_evidence import RESULTS, _canonical, _hash, _now, _time

SCHEMA = "aba-forward-v1"
SCAN_FIELDS = (
    "event_id", "sport_key", "home_team", "away_team", "event_start_utc",
    "market_type", "line_point", "prediction", "decimal_price", "bookmaker",
    "price_timestamp", "baseline_timestamp", "baseline_probability", "prediction_timestamp",
    "model_probability_source",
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


def _issues(row, clock):
    issues = []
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


def capture_scan(built, ranked, passed, *, route, limits, path=None, now=None):
    """Atomically persist every built selection, including duplicate observations and abstentions."""
    if route not in ("pro_predictor", "pro_predictor_volume"):
        raise ValueError("Unknown scan route")
    if not built or any("prediction_timestamp" not in row or "event_start_utc" not in row for row in built):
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
            row = {k: _scalar(source.get(k)) for k in SCAN_FIELDS}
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
            if "not_pre_event" in row["quality_issues"] or "invalid_prediction_time" in row["quality_issues"]:
                # Audit the exclusion without manufacturing a historical forecast.
                row.update(decision="excluded", original_probability=None, decision_probability=None,
                           baseline_probability=None)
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
    for body, digest in con.execute("SELECT body,digest FROM results WHERE id=? AND channel=? ORDER BY seq", (pid, channel)):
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
        return {"forecast": forecast, **{c: _history(con, forecast, c) for c in ("manual", "provider")}}


def _append(con, forecast, grade, channel, previous, clock, *, source_hash=None, observed=None):
    start = _stamp(forecast["event_start_utc"])
    captured = _stamp(forecast["captured_at"])
    if grade not in RESULTS or not start or not captured <= (observed or clock) <= clock or captured >= start:
        raise ValueError("Invalid result status or chronology")
    if grade not in ("postponed", "cancelled") and (observed or clock) <= start:
        raise ValueError("Outcome before event")
    revisions = _history(con, forecast, channel)
    parent = revisions[-1] if revisions else forecast
    if parent["sha256"] != previous or _stamp(parent["captured_at"]) > clock:
        raise ValueError("Stale or ambiguous correction")
    pid = forecast["prediction_id"]
    body = dict(prediction_id=pid, channel=channel, previous=previous,
                grade=grade, captured_at=clock.isoformat(), independently_verified=False,
                source_sha256=source_hash, source_updated_at=observed.isoformat() if observed else None)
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
        if line is not None or pick not in (home, away) or by_team[home] == by_team[away]:
            return None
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
            if counts[event["id"]] != 1 or not observed or not start or not start < observed <= clock:
                continue
            for (pid,) in con.execute("SELECT id FROM forecasts WHERE event_id=?", (event["id"],)):
                forecast = _forecast(con, pid)
                grade = _score_grade(forecast, event)
                if grade is None or _stamp(forecast["captured_at"]) >= start:
                    continue
                revisions = _history(con, forecast, "provider")
                parent = revisions[-1] if revisions else forecast
                if revisions and _stamp(parent["source_updated_at"]) >= observed:
                    continue
                _append(con, forecast, grade, "provider", parent["sha256"], clock,
                        source_hash=_hash(event), observed=observed)
                updated += 1
    return updated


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
                legs = [_forecast(con, leg_id) for leg_id in forecast["leg_ids"]]
                if [leg["sha256"] for leg in legs] != forecast["leg_digests"]:
                    raise ValueError("Changed ticket references")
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
