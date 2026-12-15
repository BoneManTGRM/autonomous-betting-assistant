import sqlite3
import pytest

from autonomous_betting_agent import forward_ledger as ledger
from tests.test_forward_ledger import capture, source, feed, NOW
from datetime import timedelta
from tools.forward_snapshot import copy_journal, private_path


def test_consistent_live_snapshot_and_non_destructive_restore(tmp_path):
    src, dst, restored = (tmp_path / name for name in ("live.sqlite", "snapshot", "restored.sqlite"))
    legs = capture(src, source(), source(event_id="two"), passed=(0, 1))
    ledger.record_ticket("parlay", [r["prediction_id"] for r in legs], model_version="sim", path=src, now=NOW)
    ledger.reconcile_scores([feed(), feed(id="two")], path=src, now=NOW + timedelta(hours=4))
    receipt = copy_journal(src, dst)
    assert receipt["observations"] == receipt["receipts"] == 3
    assert dst.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        copy_journal(dst, src, expected_sha256=receipt["sha256"])
    with pytest.raises(ValueError, match="digest"):
        copy_journal(dst, restored, expected_sha256="0"*64)
    assert not restored.exists()
    assert copy_journal(dst, restored, expected_sha256=receipt["sha256"]) == receipt
    assert ledger.observation_summary(path=src) == ledger.observation_summary(path=restored)
    capture(restored, source(event_id="fresh"))
    assert ledger.observation_summary(path=src)["kinds"]["straight"]["observations"] == 2


def test_invalid_data_never_published(tmp_path):
    src, dst = tmp_path / "local", tmp_path / "backup"
    capture(src, source())
    with sqlite3.connect(src) as db:
        db.execute("DROP TRIGGER prevent_forecasts_update")
        db.execute("UPDATE forecasts SET digest='broken'")
    with pytest.raises(ValueError, match="integrity"):
        copy_journal(src, dst)
    assert not dst.exists() and not list(tmp_path.glob(".aba-private-*"))


def test_refuse_public_or_repo_destinations(tmp_path):
    with pytest.raises(ValueError):
        private_path("private-should-never-be-here.sqlite")
    path = tmp_path / "shared"
    path.mkdir()
    path.chmod(0o755)
    with pytest.raises(ValueError):
        private_path(path / "backup.sqlite")
    path.chmod(0o700)
    (path / ".git").mkdir()
    with pytest.raises(ValueError):
        private_path(path / "backup.sqlite")


def test_sequence_gap_rejected_before_restoration(tmp_path):
    src, dst = tmp_path / "local", tmp_path / "backup"
    capture(src, source())
    ledger.reconcile_scores([feed()], path=src, now=NOW + timedelta(hours=4))
    with sqlite3.connect(src) as db:
        db.execute("DROP TRIGGER prevent_results_update")
        db.execute("UPDATE results SET seq=1")
    with pytest.raises(ValueError, match="sequence"):
        copy_journal(src, dst)
    assert not dst.exists()
