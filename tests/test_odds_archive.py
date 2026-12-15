"""Offline archive boundaries, using synthetic inputs and the real comparison."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from autonomous_betting_agent import odds_archive as archive

UTC = timezone.utc
FUTURE = datetime(2100, 1, 1, tzinfo=UTC)


def prices(stamp=None, price=2.1):
    book = dict(key="test", title="Example", markets=[dict(key="h2h", outcomes=[
        dict(name="North", price=price), dict(name="South", price=1.8)])])
    if stamp:
        book["last_update"] = stamp.isoformat()
    return json.dumps([dict(sport_key="basketball", sport_title="League", home_team="North",
                            away_team="South", commence_time="2099-07-15T18:00:00Z", id="abc",
                            bookmakers=[book], sid="private-source-marker")]).encode()


def capture(folder, data=None):
    return archive.capture_snapshot(folder, data if data is not None else prices(), "odds_json")


def test_as_of_lookup_utc_navigation_and_no_raw_payload(tmp_path):
    folder = tmp_path / "private"
    before = datetime.now(UTC)
    first = capture(folder)
    after = datetime.now(UTC)
    start = datetime.fromisoformat(first["timestamp"])
    assert before <= start <= after
    assert first["timestamp"] == first["data"]["as_of_utc"]
    assert first["source_sha256"] == hashlib.sha256(prices()).hexdigest()
    assert first["previous_timestamp"] is first["next_timestamp"] is None
    assert first["data"]["events"][0]["markets"][0]["timing"] == "undated"
    second = capture(folder, prices(price=2.4))
    assert second["previous_timestamp"] == first["timestamp"]
    assert len(list(folder.glob("*.json"))) == 2
    assert archive.load_snapshot(folder, FUTURE) == second
    offset = timezone(timedelta(hours=-6))
    for at in (start.astimezone(offset), datetime.fromisoformat(second["timestamp"]) - timedelta(microseconds=1)):
        assert archive.load_snapshot(folder, at) == {**first, "next_timestamp": second["timestamp"]}
    with pytest.raises(LookupError):
        archive.load_snapshot(folder, start - timedelta(microseconds=1))
    if os.name == "posix":
        assert all(not p.stat().st_mode & 0o077 for p in [folder, *folder.iterdir()])
    assert all(b"private-source-marker" not in p.read_bytes() for p in folder.iterdir())


def test_expired_snapshot_withdraws_market_after_process_restart(tmp_path):
    first = capture(tmp_path)
    later = capture(tmp_path, prices(datetime.now(UTC) - timedelta(days=1)))
    assert later["data"]["events"] == [] and later["data"]["exclusions"]["expired"] == 1
    assert later["digest"] != first["digest"]
    code = """from autonomous_betting_agent.odds_archive import load_snapshot
from datetime import datetime, timezone
from pathlib import Path
import json,sys
print(json.dumps(load_snapshot(Path(sys.argv[1]), datetime(2100,1,1,tzinfo=timezone.utc))))
"""
    saved = subprocess.check_output([sys.executable, "-c", code, str(tmp_path)], timeout=30)
    assert json.loads(saved) == later


def test_empty_absent_invalid_input_and_no_backdate(tmp_path):
    new = tmp_path / "private"
    with pytest.raises(LookupError):
        archive.load_snapshot(new, FUTURE)
    assert not new.exists()
    with pytest.raises(ValueError):
        archive.load_snapshot(tmp_path, datetime(2026, 1, 1))
    with pytest.raises(TypeError):
        archive.capture_snapshot(tmp_path, prices(), "odds_json", now=FUTURE)
    for invalid in (b"", b"broken", b"x"*2_000_001):
        with pytest.raises(ValueError):
            capture(tmp_path, invalid)
    assert not list(tmp_path.glob("*.json"))
    with pytest.raises(LookupError):
        archive.load_snapshot(tmp_path, FUTURE)


@pytest.mark.parametrize("action", ["modified", "deleted", "bad_index", "missing_index"])
def test_corrupt_latest_never_revives_older_quote(tmp_path, action):
    capture(tmp_path)
    capture(tmp_path, prices(datetime.now(UTC) - timedelta(days=3)))
    latest = sorted(tmp_path.glob("*.json"))[-1]
    index = tmp_path / "aba-odds.index"
    if action == "modified":
        latest.write_bytes(latest.read_bytes().replace(b"expired", b"altered"))
    elif action == "deleted":
        latest.unlink()
    elif action == "bad_index":
        index.write_bytes(index.read_bytes()[:-1])
    else:
        index.unlink()
    with pytest.raises(ValueError, match="archive_integrity"):
        archive.load_snapshot(tmp_path, FUTURE)
    with pytest.raises(ValueError, match="archive_integrity"):
        capture(tmp_path)


def test_concurrent_captures_distinct_immutable_records(tmp_path):
    folder = tmp_path / "snapshots"
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda n: capture(folder, prices(price=2+n/100)), range(18)))
    assert len({r["digest"] for r in results}) == 18
    ordered = sorted(results, key=lambda r: datetime.fromisoformat(r["timestamp"]))
    for i, result in enumerate(ordered):
        saved = archive.load_snapshot(folder, datetime.fromisoformat(result["timestamp"]))
        assert saved["digest"] == result["digest"]
        assert saved["previous_timestamp"] == (ordered[i-1]["timestamp"] if i else None)


def test_reject_repository_or_link_and_keep_errors_private(tmp_path):
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError) as err:
        capture(tmp_path / "confidential")
    assert "confidential" not in str(err.value)
    assert not (tmp_path / "confidential").exists()
    with pytest.raises(ValueError):
        capture(Path(__file__).parent)
    if os.name == "posix":
        (tmp_path / ".git").rmdir()
        shared = tmp_path / "shared"
        shared.mkdir()
        shared.chmod(0o755)
        with pytest.raises(ValueError):
            capture(shared)
        link = tmp_path / "link"
        link.symlink_to(shared)
        with pytest.raises(ValueError):
            capture(link)


def test_clock_rollback_or_tie_cannot_reorder_history(tmp_path, monkeypatch):
    first = capture(tmp_path)
    start = datetime.fromisoformat(first["timestamp"])

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return start - timedelta(seconds=1)

    with monkeypatch.context() as patch:
        patch.setattr(archive, "datetime", Clock)
        with pytest.raises(ValueError, match="archive_clock"):
            capture(tmp_path)
    assert archive.load_snapshot(tmp_path, FUTURE) == first


def test_interrupted_write_must_not_restore_an_old_market(tmp_path, monkeypatch):
    capture(tmp_path)

    def fail(_):
        raise OSError("private details")

    with monkeypatch.context() as patch:
        patch.setattr(archive.os, "fsync", fail)
        with pytest.raises(OSError, match="^archive_io_error$"):
            capture(tmp_path, prices(datetime.now(UTC) - timedelta(hours=1)))
    with pytest.raises(ValueError, match="archive_integrity"):
        archive.load_snapshot(tmp_path, FUTURE)
