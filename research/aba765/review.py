"""Paired day-level comparison. Descriptive only, with no automatic promotion."""
import csv
from collections import defaultdict
from datetime import date
import math
from pathlib import Path
import random
from statistics import mean

REFERENCE = "762"


def summary(values):
    return dict(graded=len(values), wins=sum(x > 0 for x in values),
                win_rate=mean(int(x > 0) for x in values) if values else None,
                roi=mean(values) if values else None)


def paired(base, challenger):
    common = sorted(base.keys() & challenger.keys())
    daily = defaultdict(list)
    for slot in common:
        b, c = base[slot], challenger[slot]
        if b[0] != c[0]:
            raise ValueError("Inconsistent slate dates")
        daily[b[0]].append(c[1] - b[1])
    result = dict(reference=summary([base[s][1] for s in common]),
                  challenger=summary([challenger[s][1] for s in common]),
                  dates=len(daily), delta_interval=None, worst_drop_one_date=None)
    if len(daily) >= 2:
        groups = [(sum(x), len(x)) for x in daily.values()]
        def weighted(parts):
            return sum(x for x, _ in parts) / sum(n for _, n in parts)
        rng = random.Random(765)
        sample = sorted(weighted(rng.choices(groups, k=len(groups))) for _ in range(5000))
        result.update(delta_interval=[sample[124], sample[4874]],
                      worst_drop_one_date=min(weighted(groups[:i] + groups[i+1:])
                                             for i in range(len(groups))))
    return result


def report(folder):
    ledger = defaultdict(dict)
    seen = set()
    with (Path(folder) / "results764.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            name, slot = row["model"], row["start"]
            if not name or not slot or (name, slot) in seen:
                raise ValueError("Missing or duplicate model/slot")
            seen.add((name, slot))
            series = ledger[name]
            if row["net"]:
                x = float(row["net"])
                if not math.isfinite(x) or row["won"] not in ("0.0", "1.0"):
                    raise ValueError("Invalid grade")
                if (x > 0) != bool(float(row["won"])):
                    raise ValueError("Payout and outcome disagree")
                series[slot] = (date.fromisoformat(row["date"]), x)
    if REFERENCE not in ledger:
        raise ValueError("Missing reference")
    return dict(schema="aba_research_765", research_only=True, actionable=False,
                status="HOLD", evidence="historical_individual_price_products",
                verified_unseen=0, verified_roi=None, verified_win_rate=None,
                models={k: summary([v for _, v in series.values()]) for k, series in ledger.items()},
                paired={k: paired(ledger[REFERENCE], series)
                        for k, series in ledger.items() if k != REFERENCE})
