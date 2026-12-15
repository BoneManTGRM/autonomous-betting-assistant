"""Paired, three-outcome scoring. No net returns or model selection inferred."""
from __future__ import annotations

import numpy as np

SIDES = "HDA"
REPLICATES, SEED = 10_000, 235


def paired_scores(rows, *, block):
    """Score unique, already matched fixtures. Preserve all fixtures in each resampled day."""
    # Canonical ordering also makes floating-point reductions reproducible.
    rows = sorted(rows, key=lambda r: (r[block], r["actual"], *(r[x][k] for x in ("model", "market") for k in SIDES)))
    days, groups, counts = np.unique([r[block] for r in rows], return_inverse=True, return_counts=True)
    n = len(rows)
    result = dict(scored=n, day_field=block, day_count=len(days), interval_95=None)
    if not n:
        return result
    actual = np.array([SIDES.index(r["actual"]) for r in rows])
    target = np.eye(3)[actual]
    losses = {}
    for name in ("model", "market"):
        p = np.array([[r[name][k] for k in SIDES] for r in rows], dtype=float)
        if not (np.isfinite(p).all() and (p > 0).all() and np.allclose(p.sum(axis=1), 1, atol=1e-10, rtol=0)):
            raise ValueError("invalid_distribution")
        correct = p.argmax(axis=1) == actual
        top = p.max(axis=1)
        gaps = np.bincount(np.floor(10 * top).astype(int), weights=top - correct, minlength=10)
        brier = ((p - target) ** 2).sum(axis=1)
        log_loss = -np.log(p[np.arange(n), actual])
        losses[name] = np.column_stack((brier, log_loss))
        result[name] = dict(hits=int(correct.sum()), accuracy=float(correct.mean()),
                            brier=float(brier.mean()), log_loss=float(log_loss.mean()),
                            ece10=float(np.abs(gaps).sum() / n))
    delta = losses["model"] - losses["market"]
    metrics = ("brier", "log_loss")
    result["model_minus_market"] = {name: float(delta[:, i].mean()) for i, name in enumerate(metrics)}
    # This threshold allows descriptive intervals only. A match date does
    # not establish a decision time or qualify a model for deployment.
    if n >= 100 and len(days) >= 20:
        daily = np.zeros((len(days), len(metrics)))
        np.add.at(daily, groups, delta)
        rng = np.random.default_rng(SEED)
        samples = []
        for start in range(0, REPLICATES, 100):
            ix = rng.integers(len(days), size=(min(100, REPLICATES - start), len(days)))
            samples.append(daily[ix].sum(axis=1) / counts[ix].sum(axis=1)[:, None])
        bounds = np.quantile(np.concatenate(samples), [.025, .975], axis=0)
        result["interval_95"] = {name: bounds[:, i].tolist() for i, name in enumerate(metrics)}
        result["bootstrap"] = dict(block=block, replicates=REPLICATES, seed=SEED)
    return result
