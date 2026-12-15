"""Operator-only history of local ABA Odds comparisons.

One immutable JSON file per comparison. The append-only index also guards
against missing files, including the last withdrawal. Keep digests separately
to detect wholesale replacement. A local clock and hashes do not attest to
provider authenticity, quote availability or pre-event publication.
"""
from __future__ import annotations

from bisect import bisect_right
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import NamedTuple

from .aba_odds import compare_odds

_ROOT = Path(__file__).resolve().parents[1]
_INDEX = "aba-odds.index"
_STAMP = "%Y%m%dT%H%M%S%fZ"


class _Entry(NamedTuple):
    time: datetime
    digest: str

    @property
    def name(self):
        return f"aba-{self.time.strftime(_STAMP)}-{self.digest}.json"


def _private(info, directory=False):
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise ValueError("archive_path")
    if not directory and info.st_nlink != 1:
        raise ValueError("archive_path")
    if os.name == "posix" and (info.st_mode & 0o077 or info.st_uid != os.getuid()):
        raise ValueError("archive_permissions")


def _open(path, mode):
    def opener(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)

    if path.is_symlink():
        raise ValueError("archive_path")
    return open(path, mode, opener=opener)


def _lock(stream, writing):
    # Closing the descriptor releases the lock even on a failed comparison.
    stream.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if writing else msvcrt.LK_RLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)


@contextmanager
def _archive(folder, *, writing=False):
    try:
        path = Path(folder).expanduser()
        if path.is_symlink():
            raise ValueError("archive_path")
        root = path.resolve()
        if root.is_relative_to(_ROOT) or any((p / ".git").exists() for p in (root, *root.parents)):
            raise ValueError("archive_outside_repository_required")
        if writing:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
        elif not root.exists():
            raise LookupError("no_snapshot")
        _private(root.stat(), directory=True)
        index = root / _INDEX
        if not writing and not index.exists():
            if any(root.glob("aba-*.json")):
                raise ValueError("archive_integrity")
            raise LookupError("no_snapshot")
        with _open(index, "a+b" if writing else "rb") as stream:
            _private(os.fstat(stream.fileno()))
            _lock(stream, writing)
            entries = []
            for name in sorted(p.name for p in root.glob("aba-*.json")):
                match = re.fullmatch(r"aba-([0-9]{8}T[0-9]{12}Z)-([0-9a-f]{64})\.json", name)
                if not match or stream.readline(128) != (name + "\n").encode():
                    raise ValueError("archive_integrity")
                try:
                    stamp = datetime.strptime(match[1], _STAMP).replace(tzinfo=timezone.utc)
                except ValueError:
                    raise ValueError("archive_integrity") from None
                if entries and stamp <= entries[-1].time:
                    raise ValueError("archive_integrity")
                entries.append(_Entry(stamp, match[2]))
            if stream.read(1):
                raise ValueError("archive_integrity")
            yield root, stream, entries
    except OSError:
        raise OSError("archive_io_error") from None


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _read(root, entries, i):
    entry = entries[i]
    with _open(root / entry.name, "rb") as source:
        _private(os.fstat(source.fileno()))
        raw = source.read()
    if _digest(raw) != entry.digest:
        raise ValueError("archive_integrity")
    previous = entries[i - 1] if i else None
    try:
        body = json.loads(raw)
        if (body["previous_digest"] != (previous and previous.digest)
                or body["data"]["as_of_utc"] != entry.time.isoformat()
                or not re.fullmatch("[0-9a-f]{64}", body["source_sha256"])):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError("archive_integrity") from None
    return dict(data=body["data"], source_sha256=body["source_sha256"], digest=entry.digest,
                timestamp=entry.time.isoformat(), previous_timestamp=previous and previous.time.isoformat(),
                next_timestamp=entries[i + 1].time.isoformat() if i + 1 < len(entries) else None)


def capture_snapshot(folder: Path, data: bytes, format: str) -> dict:
    """Record the comparison even when every market was excluded. No backdating."""
    if not isinstance(data, bytes) or not 0 < len(data) <= 2_000_000:
        raise ValueError("invalid_snapshot")
    with _archive(folder, writing=True) as (root, stream, entries):
        previous = entries[-1] if entries else None
        if previous:
            _read(root, entries, len(entries) - 1)
        stamp = datetime.now(timezone.utc)
        if previous and stamp <= previous.time:
            raise ValueError("archive_clock")
        report = compare_odds(data, format, now=stamp)
        body = dict(data=report, source_sha256=_digest(data), previous_digest=previous and previous.digest)
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        digest = _digest(raw)
        name = _Entry(stamp, digest).name
        with _open(root / name, "xb") as target:
            target.write(raw)
            target.flush()
            os.fsync(target.fileno())
        stream.write((name + "\n").encode())
        stream.flush()
        os.fsync(stream.fileno())
        return dict(timestamp=stamp.isoformat(), previous_timestamp=previous and previous.time.isoformat(),
                    next_timestamp=None, source_sha256=body["source_sha256"], digest=digest, data=report)


def load_snapshot(folder: Path, at: datetime) -> dict:
    """Read the last comparison at or before at. Only the next timestamp looks ahead."""
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise ValueError("timezone_required")
    try:
        cutoff = at.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError("invalid_time") from None
    with _archive(folder) as (root, _, entries):
        i = bisect_right(entries, cutoff, key=lambda entry: entry.time) - 1
        if i < 0:
            raise LookupError("no_snapshot")
        return _read(root, entries, i)
