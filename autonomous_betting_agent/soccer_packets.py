"""Session-only research receipts for full-time soccer. No feeds, betting or ledger writes."""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from io import StringIO
import re
import unicodedata
from zoneinfo import ZoneInfo

from .hit_rate_audit import soccer_audits
from .offline_learning_validation import devig_market
from .prospective_evidence import TRUST, _canonical, _hash, _now, _parse, _time
from .soccer_shadow import EMBARGO, WINDOW, evaluate_soccer_shadow, forecast_fixture
from .soccer_comparison import paired_scores

SCHEMA = "aba-soccer-comparison-v1"
LONDON = ZoneInfo("Europe/London")  # Football-Data CSV dates and kickoff times
FIELDS = ("Div", "Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG", "FTR")
SIDES = {"H": "home", "D": "draw", "A": "away"}
MAX_CSV_BYTES = 2_000_000
MAX_PACKET_BYTES = 256_000


def _label(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 100 or not value.isprintable():
        raise ValueError("fixture")
    label = unicodedata.normalize("NFC", " ".join(value.split()))
    if not label or label[0] in "=+@-" or label.casefold() in {"nan", "unknown", "null", "none", "n/a"}:
        raise ValueError("fixture")
    return label


def _instant(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|\+00:00)", value):
        raise ValueError("clock")
    return _time(value, "clock")


def _final_score(row):
    record = {key: _label(row[key]) for key in FIELDS}
    record["Date"] = datetime.strptime(record["Date"], "%d/%m/%Y").strftime("%d/%m/%Y")
    if record["HomeTeam"].casefold() == record["AwayTeam"].casefold():
        raise ValueError("history")
    if not all(re.fullmatch(r"[0-9]{1,2}", record[f]) for f in ("FTHG", "FTAG")):
        raise ValueError("history")
    home, away = int(record["FTHG"]), int(record["FTAG"])
    if record["FTR"] != ("H" if home > away else "A" if away > home else "D"):
        raise ValueError("history")
    return record


def _read_csv(raw, *, results=False, archive=False):
    """Require final score, agreement on the winner and unambiguous column names."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_CSV_BYTES:
        raise ValueError("limit")
    fields = (*FIELDS, "Time") if results else FIELDS
    odds = ("B365H", "B365D", "B365A")
    if archive:
        fields += odds
    try:
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig")), strict=True)
        if not reader.fieldnames or any(reader.fieldnames.count(k) != 1 for k in fields):
            raise ValueError
        rows = []
        for row in reader:
            if not any(row.values()):
                continue
            if None in row or len(rows) >= 2500:
                raise ValueError
            record = _final_score(row)
            if archive:
                record.update({key: row[key] for key in odds})
            if results:
                time = _label(row["Time"])
                if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", time):
                    raise ValueError
                local = datetime.strptime(record["Date"] + " " + time, "%d/%m/%Y %H:%M")
                stamp = local.replace(tzinfo=LONDON)
                if stamp.utcoffset() != stamp.replace(fold=1).utcoffset():
                    raise ValueError
                record["Time"] = stamp.astimezone(timezone.utc).isoformat()
            rows.append(record)
        if not rows:
            raise ValueError
        return rows
    except (ValueError, csv.Error, OverflowError):
        raise ValueError("results" if results else "history") from None


def _event_key(league, day, home, away):
    return _hash([league.casefold(), day, *sorted((home.casefold(), away.casefold()))])


def _build(history, *, league, home, away, kickoff, bookmaker, observed_at, prices, clock):
    try:
        start, observed = _instant(kickoff), _instant(observed_at)
        if not observed <= clock < start or clock - observed > timedelta(minutes=5):
            raise ValueError
        day = start.astimezone(LONDON).date()
        today = clock.astimezone(LONDON).date()
    except (ValueError, OverflowError):
        raise ValueError("clock") from None
    league, home, away, bookmaker = map(_label, (league, home, away, bookmaker))
    if home.casefold() == away.casefold() or start.second or start.microsecond:
        raise ValueError("fixture")
    source = re.sub(r"[\W_]+", " ", bookmaker.casefold()).strip()
    if (not source or {"average", "consensus", "avg"}.intersection(source.split())
            or source in {"best price", "best odds", "market", "market mean", "aggregate", "composite"}
            or not isinstance(prices, dict) or set(prices) != set(SIDES)
            or not all(type(v) in (int, float) and 1 < v < 1e100 for v in prices.values())):
        raise ValueError("prices")

    # Trim to the exact score inputs. Do not retain upload names, unrelated
    # columns, odds from old games, or standings that may include later results.
    useful, seen, teams = [], set(), set()
    for item in history:
        when = datetime.strptime(item["Date"], "%d/%m/%Y").date()
        pair = sorted((item["HomeTeam"].casefold(), item["AwayTeam"].casefold()))
        appearances = {(when, team) for team in pair}
        if item["Div"] != league or seen.intersection(appearances) or when >= today:
            raise ValueError("history")
        seen.update(appearances)
        if EMBARGO <= (day - when).days <= WINDOW:
            useful.append(item)
            teams.update(pair)
    if not {home.casefold(), away.casefold()} <= teams:
        raise ValueError("history")
    useful.sort(key=lambda row: tuple(row[k] for k in FIELDS))
    try:
        prediction = forecast_fixture(useful, league=league, date=day.isoformat(), home_team=home, away_team=away)
    except (ValueError, ArithmeticError):
        raise ValueError("history") from None
    if prediction["history_games"] != len(useful):
        raise ValueError("history")
    event = _event_key(league, day.isoformat(), home, away)
    market_id = "soccer-full-time-90-plus-stoppage-1x2"
    common = dict(event_id=event, market_id=market_id, bookmaker=bookmaker, available_at=observed.isoformat(),
                  snapshot_id=_hash([event, bookmaker, observed.isoformat(), prices]))
    snapshot = dict(**common, market_type="moneyline_3way", outcomes=[
        dict(**common, selection_id=side, decimal_odds=prices[key]) for key, side in SIDES.items()])
    baseline = {k: devig_market(snapshot, event_id=event, market_id=market_id, selection_id=side,
                                decision_time=clock) for k, side in SIDES.items()}
    # Avoid encoding platform-specific last bits of exp() in portable receipts.
    prediction["model"] = {k: float(format(v, ".13g")) for k, v in prediction["model"].items()}
    body = dict({**prediction, **TRUST}, schema=SCHEMA, event_id=event, kickoff=start.isoformat(),
                captured_at=clock.isoformat(), history=useful, history_sha256=_hash(useful),
                baseline_version="same-book-proportional-v1", market_snapshot=snapshot,
                market=baseline, source="manual_prices_uploaded_scores")
    return dict(**body, packet_sha256=_hash(body))


def create_packet(files: list[bytes], *, league: str, home: str, away: str, kickoff: str, bookmaker: str,
                  observed_at: str, prices: dict, now=None) -> dict:
    """Freeze one research record at submission. Requires past-day completed games only."""
    if not 1 <= len(files) <= 5:
        raise ValueError("limit")
    history = [row for raw in files for row in _read_csv(raw)]
    packet = _build(history, league=league, home=home, away=away, kickoff=kickoff, bookmaker=bookmaker,
                    observed_at=observed_at, prices=prices, clock=_now(now))
    if len(packet["history"]) > 2500 or len(_canonical(packet).encode()) > MAX_PACKET_BYTES:
        raise ValueError("limit")
    return packet


def _validate(raw, now):
    """Recompute both probabilities from the packet's frozen inputs, never from results."""
    try:
        packet = _parse(raw.decode("utf-8"), max_bytes=MAX_PACKET_BYTES)
        clock = _instant(packet["captured_at"])
        history = packet["history"]
        if (clock > now or not isinstance(history, list) or len(history) > 2500
                or any(not isinstance(r, dict) or set(r) != set(FIELDS)
                       or _final_score(r) != r for r in history)):
            raise ValueError
        snap = packet["market_snapshot"]
        replay = _build(history, league=packet["league"], home=packet["home_team"], away=packet["away_team"],
                        kickoff=packet["kickoff"], bookmaker=snap["bookmaker"], observed_at=snap["available_at"],
                        prices={k: v["decimal_odds"] for k, v in zip(SIDES, snap["outcomes"], strict=True)}, clock=clock)
        if _canonical(replay) != _canonical(packet):
            raise ValueError
        return packet
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError, AttributeError):
        raise ValueError("packet") from None


def review_packets(packets: list[bytes], results: bytes, *, now=None) -> dict:
    """Compare on identical fixtures, never replacing a pending first entry with a later one."""
    if not 1 <= len(packets) <= 200 or any(not isinstance(p, bytes) or len(p) > MAX_PACKET_BYTES for p in packets):
        raise ValueError("limit")
    clock = _now(now)
    groups = defaultdict(list)
    for raw in packets:
        packet = _validate(raw, clock)
        groups[packet["event_id"]].append(packet)
    appearances = defaultdict(set)
    for eid, observations in groups.items():
        first = observations[0]
        for team in (first["home_team"], first["away_team"]):
            appearances[first["league"].casefold(), first["date"], team.casefold()].add(eid)
    scores = defaultdict(list)
    for score in _read_csv(results, results=True):
        date = datetime.strptime(score["Date"], "%d/%m/%Y").date().isoformat()
        eid = _event_key(score["Div"], date, score["HomeTeam"], score["AwayTeam"])
        if score not in scores[eid]:
            scores[eid].append(score)
        for team in (score["HomeTeam"], score["AwayTeam"]):
            appearances[score["Div"].casefold(), date, team.casefold()].add(eid)
    conflicts = {eid for events in appearances.values() if len(events) > 1 for eid in events}

    paired, candidates = [], []
    rows = []
    for eid, observations in sorted(groups.items()):
        observations.sort(key=lambda p: (p["captured_at"], p["packet_sha256"]))
        first = observations[0]
        matches = scores[eid]
        status, actual = "pending", None
        home = first["home_team"].casefold()
        ambiguous = (any(p["home_team"].casefold() != home for p in observations)
                     or any(p["captured_at"] == first["captured_at"] and p != first for p in observations))
        if eid in conflicts or len(matches) > 1 or ambiguous:
            status = "conflict"
        elif matches:
            result = matches[0]
            if result["HomeTeam"].casefold() != home:
                status = "conflict"
            elif result["Time"] != first["kickoff"]:
                status = "time_mismatch"
            elif clock - _instant(first["kickoff"]) < timedelta(minutes=90):
                status = "too_early"
            else:
                status, actual = "scored", result["FTR"]
                paired.append(dict(model=first["model"], market=first["market"], actual=actual,
                                   decision_day=first["captured_at"][:10]))
        # Result conflicts must remain visible as unresolved picks. Only a
        # conflict in the original forecast prevents choosing a unique side.
        if not ambiguous:
            outcomes = first["market_snapshot"]["outcomes"]
            candidates.append(dict(first, actual=actual, decision_day=first["captured_at"][:10],
                                   odds={k: v["decimal_odds"] for k, v in zip(SIDES, outcomes, strict=True)}))
        for index, packet in enumerate(observations):
            rows.append(dict(event=f"{packet['date']} · {packet['home_team']} vs {packet['away_team']}",
                             event_id=eid, packet_sha256=packet["packet_sha256"], actual=None if index else actual,
                             score=matches[0] if actual and not index else None,
                             status="duplicate" if index else status))
    summary = paired_scores(paired, block="decision_day")
    scored = summary["scored"]
    pending = sum(row["status"] == "pending" for row in rows)
    return dict(submitted=len(packets), unique_events=len(groups), duplicates=len(packets)-len(groups),
                scored=scored, pending=pending, excluded=len(groups)-scored-pending,
                target_audits=soccer_audits(candidates, population=len(groups)),
                summary=summary, **{f"{name}_{metric}": summary.get(name, {}).get(metric)
                                    for name in ("model", "market") for metric in ("brier", "log_loss")},
                rows=rows, schema=SCHEMA, reviewed_at=clock.isoformat(), **TRUST)


def compare_archive(earlier: bytes, later: bytes, *, now=None) -> dict:
    """Replay two strictly ordered completed archives. Never create pregame records."""
    history = _read_csv(earlier)
    test = _read_csv(later, archive=True)

    def day(r):
        return datetime.strptime(r["Date"], "%d/%m/%Y").date()

    start, end = min(map(day, test)), max(map(day, test))
    league = test[0]["Div"]
    if (max(map(day, history)) >= start or end >= _now(now).astimezone(LONDON).date()
            or any(row["Div"] != league for row in history + test)):
        raise ValueError("archive")
    replay = evaluate_soccer_shadow(history + test, league=league, start=start, end=end)
    warmup_excluded = [r for r in replay["exclusions"] if r["date"] < start.isoformat()]
    excluded = [r for r in replay["exclusions"] if r["date"] >= start.isoformat()]
    population = len({_event_key(league, r["Date"], r["HomeTeam"], r["AwayTeam"]) for r in test})
    return dict(replay, **TRUST, target_audits=soccer_audits(replay["forecasts"], population=population),
                schema="aba-retrospective-soccer-v1", historical_only=True,
                quote_time_verified=False, baseline="B365H/B365D/B365A proportional",
                league=league, start=start.isoformat(), end=end.isoformat(),
                history_rows=len(history), history_exclusions=warmup_excluded, test_rows=len(test),
                exclusions=excluded, summary=paired_scores(replay["forecasts"], block="date"))
