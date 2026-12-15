"""Read an explicit JSON dataset and print a non-promoting offline report."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import sqlite3
import json
from pathlib import Path

from autonomous_betting_agent.offline_learning_validation import run_offline_validation


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Do not let JSON last-write-wins semantics hide conflicting evidence."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _register_holdout(path: Path, report: dict) -> None:
    """Commit event hashes atomically before disclosing any final evaluation.

    This detects overlap within one private registry, including reruns with
    changed labels, market subsets or split dates. It cannot prevent deletion,
    event relabeling or inspection outside the controlled workflow.
    """
    events = {hashlib.sha256(row["event_id"].encode()).hexdigest()
              for row in report["holdout"]["predictions"]}
    if not events:
        raise ValueError("no eligible holdout to register")
    observed = report["event_fingerprints"]
    prospective = set(observed["holdout"])
    registry = path.expanduser().resolve()
    if registry.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("use a private holdout registry outside the checkout")
    registry.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(registry)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS holdouts(
            event_sha256 TEXT PRIMARY KEY, evaluated_utc TEXT NOT NULL,
            partition_sha256 TEXT NOT NULL, protocol TEXT NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS exposed(event_sha256 TEXT PRIMARY KEY)")
        for table in ("exposed", "holdouts"):
            for verb in ("DELETE", "UPDATE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS no_{verb}_{table} BEFORE {verb} ON {table}
                    BEGIN SELECT RAISE(ABORT, 'append-only registry'); END""")
        # A development result inspected last week is no longer a fresh
        # holdout. Earlier results may still train a genuinely new cohort.
        for digest in prospective:
            if db.execute("SELECT 1 FROM exposed WHERE event_sha256=? UNION ALL "
                          "SELECT 1 FROM holdouts WHERE event_sha256=?", (digest, digest)).fetchone():
                raise ValueError("holdout event already evaluated. Reserve fresh events before comparison")
        db.executemany("INSERT OR IGNORE INTO exposed VALUES (?)",
                       ((digest,) for group in observed.values() for digest in group))
        stamp = datetime.now(timezone.utc).isoformat()
        digest = report["partition_sha256"]["holdout"]
        version = report["sport_challenger"]["version"]
        try:
            db.executemany("INSERT INTO holdouts VALUES (?, ?, ?, ?)",
                           [(event, stamp, digest, version) for event in sorted(events)])
        except sqlite3.IntegrityError as exc:
            raise ValueError("holdout event already evaluated. Reserve fresh events before comparison") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline observation-only calibration experiment. Never writes learning state.")
    parser.add_argument("input_json", type=Path, help="Explicit verified records; no automatic ledger discovery")
    parser.add_argument("--train-before", required=True)
    parser.add_argument("--holdout-from", required=True)
    parser.add_argument("--evaluation-as-of", required=True)
    parser.add_argument("--holdout-registry", type=Path,
                        help="Private SQLite registry outside the checkout. Reject reused holdout events")
    args = parser.parse_args(argv)
    try:
        rows = json.loads(args.input_json.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(rows, list):
            raise ValueError("input JSON must be a list of verified observations")
        report = run_offline_validation(rows, train_before=args.train_before, holdout_from=args.holdout_from,
                                        evaluation_as_of=args.evaluation_as_of)
        if args.holdout_registry:
            _register_holdout(args.holdout_registry, report)
        report["holdout_reuse_checked_locally"] = bool(args.holdout_registry)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0 if report["status"] == "REVIEW_CANDIDATE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
