"""NBA moneyline price filter and chronological, paper-only replay.

Consume ABA's existing baseline_components_json receipts. This module
does not fetch prices, write to the ledger, choose stakes, or place bets.
"""
from collections import Counter
from datetime import datetime, timezone
from math import isfinite, fsum
from statistics import median
import argparse
import json

NBA = "basketball_nba"


def _time(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("timestamp_missing_zone")
    return stamp.astimezone(timezone.utc)


def _receipt(value):
    return json.loads(value) if isinstance(value, str) else value


def _contract(receipt):
    sides = tuple(s["selection"] for s in receipt["selections"])
    home, away = receipt["home_team"], receipt["away_team"]
    if (receipt["sport_key"] != NBA or receipt["market"] != "h2h" or not receipt["event_id"]
            or not home or not away or home == away or len(sides) != 2 or set(sides) != {home, away}
            or any(s["line"] is not None for s in receipt["selections"])):
        raise ValueError("not_exact_nba_moneyline")
    return receipt["event_id"], home, away, _time(receipt["event_start_utc"])


def _quotes(receipt, as_of, max_age):
    quotes, seen = {}, set()
    for book in receipt["books"]:
        key = book["book_key"].strip().casefold()
        if not key or key in seen:
            raise ValueError("ambiguous_book")
        seen.add(key)
        try:
            age = (as_of - _time(book["price_timestamp"])).total_seconds()
            prices = tuple(book["decimal_odds"])
            if (0 <= age <= max_age and len(prices) == 2
                    and all(type(p) in {int, float} and isfinite(p) and p > 1 for p in prices)):
                quotes[key] = prices
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return quotes


def _reference(quotes, target, side):
    values = [(1 / p[side]) / fsum(1 / x for x in p)
              for key, p in quotes.items() if key != target]
    return median(values) if len(values) >= 3 else None


def assess(row, *, cutoff, uncertainty=0.025, cost=0.005, max_age=300):
    """Evaluate one already-recorded baseline pick. Outcomes never enter its gate."""
    entry = _receipt(row["entry_receipt"])
    event, home, away, start = _contract(entry)
    pick_at, seen_at = _time(row["pick_at"]), _time(row["entry_observed_at"])
    if not cutoff <= pick_at < start or not 0 <= (pick_at - seen_at).total_seconds() <= max_age:
        raise ValueError("outside_holdout_or_stale_entry")
    selection = row["selection"]
    side = [s["selection"] for s in entry["selections"]].index(selection)
    offered_book = row["offered_book"].strip().casefold()
    entry_quotes = _quotes(entry, seen_at, max_age - (pick_at - seen_at).total_seconds())
    if offered_book not in entry_quotes:
        raise ValueError("unverified_entry_price")
    price = entry_quotes[offered_book][side]
    if type(row["entry_odds"]) not in {int, float} or row["entry_odds"] != price:
        raise ValueError("entry_does_not_match_recorded_pick")
    reference = _reference(entry_quotes, offered_book, side)
    lower_ev = (max(0, reference - uncertainty) * price - 1 - cost
                if reference is not None else None)
    reason = ("insufficient_reference_books" if lower_ev is None else
              "paper_pass" if lower_ev > 0 else "edge_below_buffer")

    closing_value = None
    try:
        close = _receipt(row["close_receipt"])
        seen_close = _time(row["close_observed_at"])
        if (_contract(close) == (event, home, away, start)
                and pick_at < seen_close <= start
                and (start - seen_close).total_seconds() <= max_age):
            close_side = [s["selection"] for s in close["selections"]].index(selection)
            closing = _reference(_quotes(close, seen_close, max_age - (start - seen_close).total_seconds()),
                                 offered_book, close_side)
            if closing is not None:
                closing_value = price * closing - 1
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        pass
    return event, start, price, selection, reason, closing_value, lower_ev


def _metrics(rows, cost):
    balance = peak = drawdown = 0.0
    wins = 0
    close = []
    for _, _, price, win, _, clv in sorted(rows):
        wins += win
        balance += (price - 1 if win else -1) - cost
        peak = max(peak, balance)
        drawdown = max(drawdown, peak - balance)
        if clv is not None:
            close.append(clv)
    return {"settled": len(rows), "wins": wins, "net_units": balance,
            "net_roi": balance / len(rows) if rows else None,
            "max_drawdown_units": drawdown, "closing_value_samples": len(close),
            "mean_closing_value": fsum(close) / len(close) if close else None}


def compare(rows, *, cutoff, as_of, uncertainty=0.025, cost=0.005, max_age=300):
    """Compare fixed arms out of time, one pick per event, with missingness disclosed."""
    cutoff, as_of = _time(cutoff), _time(as_of)
    if not (cutoff < as_of and 0 <= uncertainty < 0.5 and 0 <= cost < 1 and 0 < max_age <= 900):
        raise ValueError("invalid_replay_configuration")
    counts = Counter()
    eligible = []
    event_counts = Counter()
    for row in rows:
        try:
            event = _contract(_receipt(row["entry_receipt"]))[0]
            event_counts[event] += 1
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    for row in rows:
        try:
            event, start, price, select, reason, clv, _ = assess(
                row, cutoff=cutoff, uncertainty=uncertainty, cost=cost, max_age=max_age)
            if event_counts[event] != 1:
                counts["duplicate_event"] += 1
                continue
            counts[reason] += 1
            if not row.get("settled_at") or not row.get("winner"):
                counts["unsettled_or_unverified"] += 1
                continue
            settled = _time(row["settled_at"])
            receipt = _receipt(row["entry_receipt"])
            if not start < settled <= as_of or row["winner"] not in {receipt["home_team"], receipt["away_team"]}:
                counts["unsettled_or_unverified"] += 1
                continue
            eligible.append((settled, event, price, row["winner"] == select, reason, clv))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            counts["invalid_or_unverifiable_entry"] += 1
    return {"mode": "paper_only", "cutoff": cutoff.isoformat(), "as_of": as_of.isoformat(),
            "uncertainty_probability_points": uncertainty, "cost_units": cost, "max_quote_age_seconds": max_age,
            "input_rows": len(rows), "dispositions": dict(counts),
            "baseline_matched": _metrics(eligible, cost),
            "price_filter": _metrics([r for r in eligible if r[4] == "paper_pass"], cost)}


def capture_nba_receipts(summaries, captured_at):
    """Export one exact pregame moneyline receipt per NBA event already fetched."""
    observed = _time(captured_at)
    receipts = {}
    conflicts = set()
    for summary in summaries:
        if getattr(summary, "sport_key", None) != NBA:
            continue
        for outcome in summary.outcomes:
            if getattr(outcome, "market", None) != "h2h":
                continue
            raw = getattr(outcome, "baseline_components_json", "")
            if not isinstance(raw, str) or not 0 < len(raw) <= 64_000:
                continue
            try:
                receipt = _receipt(raw)
                event, home, away, start = _contract(receipt)
                if (event, home, away, start) != (summary.event_id, summary.home_team,
                                                  summary.away_team, _time(summary.commence_time)):
                    continue
                if observed >= start or not _quotes(receipt, observed, 900):
                    continue
                if event in receipts and receipts[event] != receipt:
                    conflicts.add(event)
                receipts[event] = receipt
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                continue
    return [{"snapshot_observed_at": observed.isoformat(), "receipt": receipts[event]}
            for event in sorted(receipts) if event not in conflicts]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON array of timestamped baseline picks and ABA market receipts")
    parser.add_argument("--cutoff", required=True, help="Predeclared start of the held-out period (ISO UTC)")
    parser.add_argument("--as-of", required=True, help="Only results settled by this ISO UTC instant count")
    args = parser.parse_args()
    with open(args.input, encoding="utf-8") as handle:
        rows = json.load(handle)
    if not isinstance(rows, list):
        parser.error("input must be an array")
    print(json.dumps(compare(rows, cutoff=args.cutoff, as_of=args.as_of), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
