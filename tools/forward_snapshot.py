"""Private operator CLI. Run on the journal host, never through a public app route.

Use a private encrypted volume with directory permissions 0700. Keep the printed
SHA-256 separately. A snapshot by itself does not attest to pre-event timing.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from autonomous_betting_agent import forward_ledger as ledger


def private_path(path):
    path = Path(path).expanduser()
    if path.is_symlink():
        raise ValueError("A private file is required")
    path = path.resolve()
    if path.is_relative_to(ledger.ROOT) or any((p / ".git").exists() for p in path.parents):
        raise ValueError("Use a path outside version control")
    if not path.parent.is_dir() or path.parent.stat().st_mode & 0o077:
        raise ValueError("Use a private directory with mode 0700")
    return path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path):
    """Validate all records, including revisions of overlapping observations."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        if db.execute("SELECT 1 FROM results r LEFT JOIN forecasts f ON r.id=f.id WHERE f.id IS NULL").fetchone():
            raise ValueError("Orphan result")
        observations = receipts = 0
        for pid, event_id in db.execute("SELECT id, event_id FROM forecasts"):
            row = ledger._forecast(db, pid)
            if (row["schema"] != ledger.SCHEMA or row.get("event_id") != event_id
                    or row["kind"] not in ("straight", "chain", "parlay")):
                raise ValueError("Incompatible forecast")
            if row["kind"] != "straight":
                ledger._ticket_legs(db, row)
            for channel in ("manual", "provider", "steps"):
                for revision in ledger._history(db, row, channel):
                    if channel == "steps":
                        fresh = ledger._forecast(db, revision["fresh_prediction_id"])
                        if row["kind"] != "chain" or fresh["sha256"] != revision["fresh_digest"]:
                            raise ValueError("Invalid reassessment")
                    receipts += 1
            observations += 1
        if db.execute("SELECT count(*) FROM results").fetchone()[0] != receipts:
            raise ValueError("Unexpected receipt channel")
        return dict(observations=observations, receipts=receipts)


def copy_journal(source, destination, *, expected_sha256=None):
    """Create a consistent snapshot, or restore a pinned snapshot to a new file."""
    src, dst = private_path(source), private_path(destination)
    if not src.is_file() or src.stat().st_mode & 0o077:
        raise ValueError("Expected a private journal with mode 0600")
    if expected_sha256 is not None and not hmac.compare_digest(digest(src), expected_sha256):
        raise ValueError("Snapshot digest mismatch")
    if dst.exists() or any(Path(str(dst) + s).exists() for s in ("-wal", "-shm", "-journal")):
        raise FileExistsError("Restore and backup never overwrite journals or SQLite companion files")
    with NamedTemporaryFile(dir=dst.parent, prefix=".aba-private-") as tmp:
        work = Path(tmp.name)
        if expected_sha256 is None:
            # sqlite3.backup includes committed pages even if a live writer uses WAL.
            with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as db, \
                    closing(sqlite3.connect(work)) as snapshot:
                db.backup(snapshot)
        else:
            with src.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    tmp.write(block)
            tmp.flush()
            if not hmac.compare_digest(digest(work), expected_sha256):
                raise ValueError("Snapshot changed during restoration")
        report = verify(work)
        os.fsync(tmp.fileno())
        report["sha256"] = digest(work)
        os.link(work, dst)  # Publish a complete snapshot only if the name is still unused.
    return report


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("action", choices=("backup", "restore"))
    args.add_argument("snapshot", type=Path)
    args.add_argument("--journal", type=Path, default=ledger.default_path())
    args.add_argument("--sha256", help="Required for restore. Use the separately retained backup digest.")
    flags = args.parse_args()
    try:
        if flags.action == "restore" and flags.sha256:
            report = copy_journal(flags.snapshot, flags.journal, expected_sha256=flags.sha256)
        elif flags.action == "backup" and flags.sha256 is None:
            report = copy_journal(flags.journal, flags.snapshot)
        else:
            args.error("Use --sha256 only and always with restore")
    except (ValueError, sqlite3.Error, OSError, KeyError, TypeError) as exc:
        args.error(str(exc))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
