"""Offline regressions for the two operator views of recorded forecast errors."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import pytest

from autonomous_betting_agent.local_calibration_review import review_calibration
from autonomous_betting_agent.odds_lock_tools import lock_rows, proof_hash, proof_id_from_hash
from autonomous_betting_agent.storage import LocalStorage


NOW = datetime(2026, 5, 5, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def record(**changes):
    row = {
        "ledger_type": "official", "locked_at_utc": "2026-05-01T00:00:00Z", "event_start_utc": "2026-05-02T00:00:00Z",
        "event": "A at B", "sport": "soccer", "market_type": "moneyline", "prediction": "B",
        "decimal_price": 2.0, "model_probability": 0.7, "bookmaker": "Book", "agent_decision": "play_small",
        **changes,
    }
    row["proof_hash"] = proof_hash(row)
    row["proof_id"] = proof_id_from_hash(row["proof_hash"])
    return row


def test_scores_only_locked_probability_on_an_identical_set():
    rows = [
        record(result_status="win", learned_model_probability=1, graded_at_utc="2026-05-02T02:00:00Z"),
        record(graded_result="loss", prediction="A", decimal_price=3.0, model_probability=.4),
        record(grade="loss", event="Q at R", model_probability=None, learned_model_probability=.05),
    ]
    before = deepcopy(rows)
    report = review_calibration(rows, now=NOW)
    assert rows == before
    assert report["rows"] == 3 and report["scored"] == 2 and report["events"] == 1
    assert report["brier"] == pytest.approx((.3 ** 2 + .4 ** 2) / 2)
    assert report["price_brier"] == pytest.approx((.5 ** 2 + (1/3) ** 2) / 2)
    assert report["missing_grade_times"] == 1
    assert report["exclusions"] == {"values": 1}
    assert sum(x["sample_size"] for x in report["buckets"]) == 2
    assert sum(x["sample_size"] for x in report["odds_bands"]) == 2


@pytest.mark.parametrize("reason, changes", [
    ("ledger", {"ledger_type": "research"}),
    ("ledger", {"ledger_type": "quarantine"}),
    ("ledger", {"demonstration_mode": True}),
    ("ledger", {"proof_source_type": "lock_ready_verified_tracker"}),
    ("ledger", {"odds_audit_status": "failed"}),
    ("ledger", {"odds_audit_status": "pass", "audit_status": "blocked"}),
    ("ledger", {"is_demo": True}),
    ("ledger", {"is_fixture": "yes"}),
    ("blocked", {"sports_analysis_supported": "false"}),
    ("blocked", {"model_probability_source": "market_baseline"}),
    ("blocked", {"agent_decision": "watch_only"}),
    ("blocked", {"official_lock_ready": "false"}),
    ("copy", {"local_duplicate_copy": True}),
    ("identity", {"prediction": ""}),
    ("chronology", {"locked_at_utc": "2026-05-01T00:00:00"}),
    ("chronology", {"locked_at_utc": "2026-05-02T00:00:00Z"}),
    ("chronology", {"event_start_utc": "2026-05-07T00:00:00Z"}),
    ("chronology", {"event_start_time": "2026-05-02T06:00:00Z"}),
    ("grade_time", {"grade": "win", "graded_at_utc": "2026-05-02T00:00:00Z"}),
    ("grade_time", {"grade": "win", "graded_at_utc": "2026-05-06T00:00:00Z"}),
    ("values", {"model_probability": 1.5}),
    ("values", {"model_probability": ".65%"}),
    ("values", {"decimal_price": "inf"}),
    ("conflict", {"result_status": "won", "grade": "loss"}),
    ("conflict", {"result": "pending", "grade": "win"}),
    ("unresolved", {"grade": "void"}),
    ("unresolved", {"grade": "push"}),
    ("unresolved", {"profit_units": 10}),
])
def test_explains_exclusions_and_does_not_show_scores_without_evidence(reason, changes):
    report = review_calibration([record(**changes)], now=NOW)
    assert report["exclusions"] == {reason: 1}
    assert report["decisions"][0]["reason"] == reason
    assert report["scored"] == report["events"] == 0
    assert report["brier"] is report["price_brier"] is None
    assert report["buckets"] == report["odds_bands"] == []


@pytest.mark.parametrize("field, value", [
    ("proof_hash", ""), ("proof_id", "OLP-other"), ("model_probability", .95), ("decimal_price", 2.3),
])
def test_no_grading_if_covered_values_or_id_changed(field, value):
    row = record(grade="win")
    row[field] = value
    assert review_calibration([row], now=NOW)["exclusions"] == {"digest": 1}


def test_duplicate_selections_excluded_before_grading_and_filters():
    rows = [
        record(grade="win"),
        record(ledger_type="client", event=" a AT   b ", market_type="h2h", bookmaker="Other", grade="pending",
               event_start_utc="2026-05-01T18:00:00-06:00"),
        record(ledger_type="research", grade="win"),
        record(ledger_type="official_plus_ev_future_only", event_start_utc="2026-05-03T00:00:00Z", result="ganó"),
    ]
    report = review_calibration(rows, now=NOW)
    assert report["exclusions"] == {"repeat": 2, "ledger": 1}
    assert report["scored"] == report["events"] == 1
    assert report["brier"] == pytest.approx(.09)
    filtered = review_calibration(reversed(rows), now=NOW, ledger="official")
    assert filtered["rows"] == 2 and filtered["scored"] == 1
    assert filtered["exclusions"] == {"repeat": 1}


def test_real_lock_to_local_grade_round_trip(tmp_path):
    row = record(event_start_utc="2099-02-02T00:00:00Z")
    for key in ("proof_hash", "proof_id", "locked_at_utc"):
        row.pop(key)
    saved = lock_rows([row], strict=True, require_future=True).to_dict("records")[0]
    store = LocalStorage(tmp_path / "test.sqlite", tmp_path / "csv")
    store.save_row(saved, ledger_type="official")
    assert store.update_grade(saved["proof_id"], "win")
    assert review_calibration(store.load_rows())["exclusions"] == {"chronology": 1}
    # A result entered before start stays excluded even when reviewed later.
    after = datetime(2099, 2, 3, tzinfo=timezone.utc)
    assert review_calibration(store.load_rows(), now=after)["exclusions"] == {"grade_time": 1}
    properly_graded = {**store.load_rows()[0], "graded_at_utc": "2099-02-02T03:00:00Z"}
    store.save_row(properly_graded)
    assert review_calibration(store.load_rows(), now=after)["brier"] == pytest.approx(.09)


@pytest.mark.parametrize("page", ["local_control_center", "local_calibration_dashboard"])
def test_shared_view_bilingual_and_filters_only_eligible_rows(tmp_path, monkeypatch, page):
    from streamlit.testing.v1 import AppTest
    from autonomous_betting_agent import storage

    store = LocalStorage(tmp_path / "test.sqlite", tmp_path / "csv")
    store.save_row(record(result_status="win"), ledger_type="official")
    store.save_row(record(event="C at D", grade="loss"), ledger_type="research")
    monkeypatch.setattr(storage, "LocalStorage", lambda: store)
    app = AppTest.from_file(str(ROOT / "streamlit_app.py")).run(timeout=45)
    app.switch_page(f"pages/{page}.py").run(timeout=45)
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Scored rows"] == "1 / 2"
    assert metrics["Model Brier score"] == "0.0900"
    assert metrics["Price Brier score"] == "0.2500"
    app.radio(key=f"aba_radio_{page}_language").set_value("Español").run(timeout=45)
    assert not app.exception
    assert {m.label: m.value for m in app.metric}["Filas evaluadas"] == "1 / 2"
    app.selectbox(key="aba_calibration_ledger").set_value("research").run(timeout=45)
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Filas evaluadas"] == "0 / 1"
    assert "Brier del modelo" not in metrics
