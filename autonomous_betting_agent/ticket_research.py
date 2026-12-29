"""Pure scenario and private replay adapters. No ledger or provider calls."""
from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

LAB = Path(__file__).resolve().parents[1] / "research" / "aba765"
MODELS = ("762", "baseball", "market", "hybrid", "repair", "strict")
OUTPUTS = ("families764.csv", "adversary.csv", "failure764.csv", "chain764.csv",
           "triples.csv", "warnings.csv", "road.csv", "results764.csv")


def number(x):
    return type(x) in (int, float) and abs(x) <= 1e12 and math.isfinite(x)


def scenario(probability, initial, delayed, delay):
    if not all(number(x) for x in (probability, initial, delayed, delay)):
        raise ValueError("Invalid input")
    if not 0 < probability <= 1 or min(initial, delayed) <= 1 or delay < 0:
        raise ValueError("Invalid range")
    required = 1 + (1.105 / probability - 1) / .8
    roi = probability * (1 + .8 * (delayed - 1)) - 1.005
    checks = dict(probability=probability >= .8, delay=delay == 300,
                  initial=initial + 1e-10 >= required + .02,
                  delayed=delayed + 1e-10 >= required, slippage=initial - delayed <= .020000001)
    return dict(required=required, roi=roi, checks=checks, meets=all(checks.values()),
                research_only=True, actionable=False, status="HOLD")


def rollover(prices, loss):
    if len(prices) not in (2, 3, 4) or type(loss) is not int or not 0 <= loss <= len(prices):
        raise ValueError("Invalid chain")
    if not all(number(x) and x > 1 for x in prices):
        raise ValueError("Invalid price")
    balance = 1.
    rows = []
    for i, price in enumerate(prices, 1):
        stake = balance
        balance *= -.005 if i == loss else .995 + .8 * (price - 1)
        rows.append((i, price, stake, balance))
        if i == loss:
            break
    return rows


def validate_stats(v):
    if not isinstance(v, dict):
        raise ValueError("Missing statistics")
    n, w = v.get("graded"), v.get("wins")
    if type(n) is not int or type(w) is not int or not 0 <= w <= n <= 10**8:
        raise ValueError("Invalid counts")
    rate, roi = v["win_rate"], v["roi"]
    if n:
        if not (number(rate) and number(roi) and math.isclose(rate, w/n)):
            raise ValueError("Invalid rates")
    elif rate is not None or roi is not None:
        raise ValueError("No grades")
    return dict(graded=n, wins=w, win_rate=rate, roi=roi)


def read_summary(raw):
    if len(raw) > 1_000_000:
        raise ValueError("Summary too large")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("schema") != "aba_research_765":
        raise ValueError("Unknown summary")
    if not (data.get("research_only") is True and data.get("actionable") is False
            and data.get("status") == "HOLD" and data.get("verified_unseen") == 0
            and data.get("evidence") == "historical_individual_price_products"
            and data.get("verified_roi") is None and data.get("verified_win_rate") is None):
        raise ValueError("Research only")
    models = {k: validate_stats(data["models"][k]) for k in MODELS}
    pairs = {}
    for key in MODELS[1:]:
        item = data["paired"][key]
        ref, alt = (validate_stats(item[k]) for k in ("reference", "challenger"))
        n, days = ref["graded"], item["dates"]
        if n != alt["graded"] or type(days) is not int or not 0 <= days <= n or bool(n) != bool(days):
            raise ValueError("Inconsistent pairing")
        for name, part in (("762", ref), (key, alt)):
            total = models[name]
            if not 0 <= total["wins"] - part["wins"] <= total["graded"] - n:
                raise ValueError("Invalid subset")
        interval, worst = item["delta_interval"], item["worst_drop_one_date"]
        if days >= 2:
            if not (isinstance(interval, list) and len(interval) == 2 and all(map(number, interval))
                    and interval[0] <= interval[1] and number(worst)):
                raise ValueError("Invalid interval")
        elif interval is not None or worst is not None:
            raise ValueError("Not enough dates")
        pairs[key] = dict(reference=ref, challenger=alt, dates=days,
                          delta_interval=interval, worst_drop_one_date=worst)
    return {k: data[k] for k in ("schema", "research_only", "actionable", "status", "evidence",
                                 "verified_unseen", "verified_roi", "verified_win_rate")} | dict(models=models, paired=pairs)


def private_replay(archive):
    """Run only an operator-configured local archive, never uploaded code."""
    with TemporaryDirectory() as root:
        result = Path(root) / "run"
        subprocess.run([sys.executable, str(LAB / "replay.py"), str(archive), str(result)],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return read_summary((result / "summary.json").read_bytes()), {
            name: (result / name).read_bytes() for name in OUTPUTS
        }


def verify_study(folder):
    """Check a separately provisioned study. Never accept trust keys from a web upload."""
    root = Path(folder).resolve()
    result = subprocess.run(
        [sys.executable, str(LAB / "blind764.py"), str(root / "plan.json"),
         (root / "pin.txt").read_text().strip(), str(root / "records.json"),
         str(root / "trust.json")], cwd=root, capture_output=True, check=True, timeout=60)
    return json.loads(result.stdout)


def current_candidates(state, source):
    from .commercial_platform_tools import normalize_workspace_id, session_rows
    from .odds_api import is_research_projection
    if source not in ("pro_predictor_latest_rows", "fresh_odds_slate_builder_rows"):
        raise ValueError("Unsupported source")
    workspace = normalize_workspace_id(state.get("aba_test_window_id") or "test_01")
    # Read this scan directly. The report selector overrides get() for handoff keys.
    snapshot = {k: state[k] for k in (source, "aba_test_window_id",
                                      "pro_predictor_latest_workspace_id") if k in state}
    rows = session_rows(snapshot, source, workspace)
    return [row for row in rows.to_dict("records") if not is_research_projection(row)]
