from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from autonomous_betting_agent.forecast_settlement import can_settle, settle_forecast
from autonomous_betting_agent.local_calibration_review import review_calibration
from autonomous_betting_agent.odds_lock_tools import proof_hash, proof_id_from_hash
from autonomous_betting_agent.storage import LocalStorage


def record(**changes):
    row = {
        "ledger_type": "official", "locked_at_utc": "2025-05-01T00:00:00Z", "event_start_utc": "2025-05-02T00:00:00Z",
        "event": "A at B", "sport": "soccer", "market_type": "moneyline", "prediction": "B",
        "decimal_price": 2.0, "model_probability": 0.7, "bookmaker": "Book", "agent_decision": "play_small",
        "result_status": "pending", **changes,
    }
    row["proof_hash"] = proof_hash(row)
    row["proof_id"] = proof_id_from_hash(row["proof_hash"])
    return row


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "locks.sqlite", tmp_path / "csv")


def submit(storage, key, grade="win", **changes):
    evidence = dict(source_name="League", source_url="https://scores.example/game/123", confirmed=True)
    return settle_forecast(storage, key, grade, **{**evidence, **changes})


@pytest.mark.parametrize("grade", ["win", "loss", "push", "void"])
def test_final_once_and_never_overwritten(storage, grade):
    pending = record()
    key = storage.save_row(pending)
    before = datetime.now(timezone.utc)
    assert submit(storage, key, grade)
    row, = storage.load_rows()
    assert before <= datetime.fromisoformat(row["graded_at_utc"]) <= datetime.now(timezone.utc)
    assert row["proof_id"] == key and row["proof_hash"] == proof_hash(row) == pending["proof_hash"]
    assert row["grade"] == row["manual_grade"] == row["result_status"] == row["result"] == grade
    assert row["settlement_method"] == "owner_manual" and row["grade_confidence"] == "manual"
    assert row["owner_confirmed_final"] is True and row["independently_verified"] is False
    assert row["result_source_url"] == "https://scores.example/game/123" and row["result_source_name"] == "League"
    assert "verified_grade" not in row and "profit_units" not in row
    assert review_calibration([row])["scored"] == int(grade in ("win", "loss"))
    assert not submit(storage, key, grade) and not storage.update_grade(key, "loss", overwrite=True)
    storage.save_rows([pending])
    assert storage.load_rows() == [row]
    assert [e["action"] for e in storage.load_audit_log()] == ["forecast_settled_manual", "row_saved"]


@pytest.mark.parametrize("changes", [
    {"ledger_type": "research"}, {"research_only": True}, {"is_demo": True}, {"official_lock_ready": False},
    {"locked_at_utc": "2025-05-03T00:00:00Z"}, {"event_start_utc": "2099-05-02T00:00:00Z"},
    {"grade": 0}, {"result_status": False, "grade": "pending"}, {"result_status": ""}, {"grade": "unknown"},
    {"result_status": "live"}, {"result": "void"}, {"outcome": "won"}, {"verified_grade": "loss"},
    {"Verified Grade": "loss"}, {"profit_units": 0}, {"winner": "B"}, {"graded_at_utc": "yesterday"},
    {"settled": True}, {"official_result": "invalid"}, {"status": "postponed"},
])
def test_reject_ineligible_or_ambiguous_rows(storage, changes):
    row = record(**changes)
    assert not can_settle(row)
    assert not submit(storage, storage.save_row(row))


@pytest.mark.parametrize("invalid", [
    {"confirmed": False}, {"confirmed": "true"}, {"grade": "pending"}, {"source_name": "  "},
    {"source_url": "http://scores.example/123"}, {"source_url": "https://user:pw@scores.example"},
    {"source_url": "https://scores.example/game?token=123"}, {"source_url": "https://scores.example/token/123"},
    {"source_url": "https://scores.example/#secret"}, {"source_url": "https://scores.example/\n"},
])
def test_invalid_evidence_never_persists(storage, invalid):
    key = storage.save_row(record())
    with pytest.raises(ValueError):
        submit(storage, key, **invalid)
    assert len(storage.load_audit_log()) == 1 and can_settle(storage.load_rows()[0])


def test_recheck_digest_and_repeats_at_save(storage):
    row = record()
    key = storage.save_row(row)
    assert can_settle(storage.load_rows()[0])
    storage.save_row({**row, "model_probability": 0.9})
    assert not submit(storage, key)
    storage.save_row(row)
    storage.save_row(record(decimal_price=2.1, ledger_type="client"))
    assert not submit(storage, key)
    storage.store = None
    assert not submit(storage, key)


def test_concurrent_submissions_settle_only_once(storage):
    key = storage.save_row(record())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda grade: submit(storage, key, grade), ["win", "loss"]))
    assert sorted(results) == [False, True]
    assert len(storage.load_audit_log()) == 2


def test_failed_audit_rolls_back(storage, monkeypatch):
    key = storage.save_row(record())

    def fail(*args, **kwargs):
        raise RuntimeError("audit failed")

    monkeypatch.setattr(storage.store, "add_audit_event", fail)
    with pytest.raises(RuntimeError):
        submit(storage, key)
    assert can_settle(storage.load_rows()[0]) and len(storage.load_audit_log()) == 1


def test_sqlite_disagrees_with_pending_payload(storage):
    key = storage.save_row(record())
    with storage.store.connect() as conn:
        conn.execute("UPDATE proof_rows SET grade = 'loss' WHERE proof_id = ?", (key,))
    assert not submit(storage, key)
    assert len(storage.load_audit_log()) == 1
