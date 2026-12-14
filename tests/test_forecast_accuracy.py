"""Known-answer checks for locked forecasts, calibrated estimates and exports."""
import csv
from datetime import datetime, timedelta, timezone

import pytest

from autonomous_betting_agent.accuracy_calibration import (
    apply_calibration, calibrate_probability, fit_calibration_model, parse_probability, read_csv_rows, result_from_row,
)
from autonomous_betting_agent.forecast_report import render_accuracy_html
from autonomous_betting_agent.local_calibration import calibration_buckets
from autonomous_betting_agent.local_calibration_review import review_calibration
from autonomous_betting_agent.local_storage_import import import_rows_to_local_storage, parse_uploaded_csv_bytes
from autonomous_betting_agent.odds_lock_tools import proof_hash, proof_id_from_hash
from autonomous_betting_agent.storage import LocalStorage

EPOCH = datetime(2025, 1, 1, tzinfo=timezone.utc)
NOW = EPOCH + timedelta(days=100)


def lock(day, **changes):
    when = EPOCH + timedelta(days=day)
    row = {
        "ledger_type": "official", "event": f"Private event {day}", "sport": "soccer",
        "market_type": "moneyline", "prediction": "Team A", "model_probability": .65,
        "bookmaker": "Private Book", "decimal_price": 2, "agent_decision": "play_small",
        "locked_at_utc": when.isoformat(), "event_start_utc": (when + timedelta(hours=2)).isoformat(),
        "graded_at_utc": (when + timedelta(hours=5)).isoformat(), "grade": "win",
        **changes,
    }
    row["proof_hash"] = proof_hash(row)
    row["proof_id"] = proof_id_from_hash(row["proof_hash"])
    return row


@pytest.mark.parametrize("text, expected", [
    ("1%", .01), ("0.5%", .005), ("0,5", .5), ("0,75 %", .0075), ("70", .7), ("0.7", .7),
    ("0,70.0", None), ("7%0", None), ("0.5%%", None), ("NaN", None), ("inf", None), (True, None),
])
def test_percent_means_percent(text, expected):
    assert parse_probability(text) == expected


def test_absent_or_thin_evidence_cannot_replace_the_raw_forecast():
    assert calibrate_probability(.86, fit_calibration_model([]))[0] == .86
    one = fit_calibration_model([{"model_probability": .2, "grade": "win"}])
    assert calibrate_probability(.2, one)[0] == .2
    assert calibrate_probability(.95, one)[0] == .95
    assert result_from_row({"result": "win", "grade": "loss"}) is None
    assert result_from_row({"grade": "perdió"}) == "loss"
    assert result_from_row({"grade": -1}) == "loss"
    assert fit_calibration_model([]).global_win_rate is None


def test_explicitly_excluded_history_does_not_meet_sample_thresholds():
    records = [lock(day) for day in range(49)]
    ignored = [lock(50, ledger_type="research"), lock(51, watch_only=True), lock(52, odds_audit_status="failed"),
               lock(53, model_probability_source="market_baseline_only"), lock(54, local_duplicate_copy="yes")]
    adjusted, report = apply_calibration([lock(70)], records + ignored)
    assert report.usable_rows == 49
    assert adjusted[0]["calibration_scope"] == "unadjusted"
    assert adjusted[0]["calibrated_probability"] == "0.65"


def test_avoid_pooling_unrelated_markets_and_weak_scopes():
    win = {"sport": "soccer", "market_type": "total", "model_probability": .65, "grade": "win"}
    loss = dict(win, market_type="spread", grade="loss")
    history = [win] * 50 + [loss] * 49
    applied, _ = apply_calibration([win, loss, dict(win, sport="other"), {"model_probability": .65}], history)
    assert applied[0]["calibration_scope"] == "soccer|total"
    assert float(applied[0]["calibrated_probability"]) == pytest.approx((50 + 25 * .65) / 75, abs=1e-6)
    assert all(entry["calibrated_probability"] == "0.65" for entry in applied[1:])


def test_boundaries_use_exact_decimal_bands_and_cap_the_final_interval():
    model = fit_calibration_model([], bucket_size=.025)
    assert calibrate_probability(.69999999999999, model)[2] == "0.675-0.70"
    assert calibrate_probability(.7, model)[2] == "0.70-0.725"
    rows = [{"model_probability": value, "grade": "win"} for value in (.89, .9, 1)]
    groups = calibration_buckets(rows, .3)
    assert [(g["bucket"], g["sample_size"]) for g in groups] == [("60%-90%", 1), ("90%-100%", 2)]


@pytest.mark.parametrize("kwargs", [{"shrinkage_strength": -1}, {"shrinkage_strength": float("nan")},
                                     {"bucket_size": float("inf")}, {"min_bucket_samples": 0}])
def test_invalid_calibration_config_is_rejected(kwargs):
    with pytest.raises(ValueError):
        fit_calibration_model([], **kwargs)


@pytest.mark.parametrize("changes", [
    {"agent_decision": "NO BET"}, {"final_action": "Watch only"}, {"watch_only": True},
    {"model_probability_source": "market consensus"}, {"probability_source": "price-only"},
    {"provider_verified": "no"}, {"lock_ready": False}, {"model_supported": False},
])
def test_denied_and_market_only_estimates_cannot_inflate_accuracy(changes):
    assert review_calibration([lock(1, **changes)], now=NOW)["exclusions"] == {"blocked": 1}


def test_calibration_gap_and_paired_errors_use_the_same_records():
    rows = [lock(1, model_probability=.7), lock(1, prediction="B", model_probability=.4, grade="loss"),
            lock(2, model_probability=.8, grade="loss", market_type="totals", decimal_price=4),
            lock(3, grade="pending")]
    report = review_calibration(rows, now=NOW)
    assert report["brier"] == pytest.approx((.09 + .16 + .64) / 3)
    assert report["event_brier"] == pytest.approx(((.09 + .16) / 2 + .64) / 2)
    assert report["event_price_brier"] == pytest.approx((.25 + .0625) / 2)
    assert report["ece"] == pytest.approx((.3 + .4 + .8) / 3)
    assert report["observed"] == pytest.approx(1 / 3)
    assert report["decisions"][1]["error"] == pytest.approx(.16)
    assert [g["rows"] for g in report["segments"]] == [2, 1]
    assert report["segments"][1]["market"] == "total"


def test_replay_only_uses_earlier_recorded_results_one_vote_per_event():
    # 50 historical events, one with a second selection, plus one holdout.
    rows = [lock(i) for i in range(50)] + [lock(0, prediction="B", grade="loss"), lock(51, grade="loss")]
    result = review_calibration(reversed(rows), now=NOW)["replay"]
    assert result["rows"] == result["events"] == 1
    assert result["dated"] == 52
    assert result["model"] == pytest.approx(.65 ** 2)
    assert result["price"] == pytest.approx(.25)
    assert result["candidate"] == pytest.approx(round((49.5 + .65 * 25) / 75, 6) ** 2)
    # The last result can change the error, never the prospective estimate.
    rows[-1]["grade"] = "win"
    updated = review_calibration(rows, now=NOW)["replay"]
    assert updated["candidate"] == pytest.approx((1 - result["candidate"] ** .5) ** 2)


@pytest.mark.parametrize("change", [
    {"graded_at_utc": ""}, {"graded_at_utc": (EPOCH + timedelta(days=50)).isoformat()},
    {"graded_at_utc": (EPOCH + timedelta(days=51)).isoformat()},
    {"market_type": "total"}, {"sport": "tennis"},
])
def test_missing_late_tied_or_unrelated_grade_cannot_unlock_a_replay(change):
    rows = [lock(0, **change)] + [lock(i) for i in range(1, 51)]
    report = review_calibration(rows, now=NOW)
    assert report["scored"] == 51
    assert report["replay"]["rows"] == 0
    assert report["replay"]["candidate"] is None


def test_replay_requires_twenty_distinct_prior_events_in_the_band():
    rows = [lock(i, model_probability=.4 if i < 31 else .65) for i in range(51)]
    rows.append(lock(49, prediction="B"))
    assert review_calibration(rows, now=NOW)["replay"]["rows"] == 0
    rows[30] = lock(30)
    assert review_calibration(rows, now=NOW)["replay"]["rows"] == 1


def test_download_is_bilingual_aggregate_only_and_escapes_labels():
    rows = [lock(1, sport="<script>alert(1)</script>"), lock(2, grade="pending")]
    report = review_calibration(rows, now=NOW)
    en, es = (render_accuracy_html(report, lang) for lang in ("en", "es"))
    assert "Historical replay" in en and "Simulación histórica" in es
    assert "No explicit win or loss" in en and "Sin victoria o derrota explícita" in es
    for doc in (en, es):
        assert "0.1225" in doc and "0.2500" in doc and "65.0%" in doc
        assert "<script" not in doc.lower() and "&lt;script" in doc.lower()
        assert "Private event" not in doc and "Private Book" not in doc and "OLP-" not in doc
        assert "Team A" not in doc and "default-src 'none'" in doc
    empty = render_accuracy_html(review_calibration([lock(3, grade="void")], now=NOW), "en")
    assert "0 of 1" in empty and "Model Brier" not in empty


@pytest.mark.parametrize("data", [b"grade,Grade\nloss,win\n", b"Result status,result_status\nloss,win\n",
                                  b"grade,result\nwin\n", b"grade\nwin,loss\n", b'grade\n"win\n'])
def test_ambiguous_grade_files_fail_before_scoring(tmp_path, data):
    path = tmp_path / "grades.csv"
    path.write_bytes(data)
    with pytest.raises((ValueError, csv.Error)):
        read_csv_rows(path)
    with pytest.raises((ValueError, csv.Error)):
        parse_uploaded_csv_bytes(data)


def test_import_cannot_rewrite_a_different_ledger_or_promote_research(tmp_path):
    store = LocalStorage(tmp_path / "proof.db", tmp_path / "csv")
    original = lock(1, grade="loss")
    store.save_row(original, ledger_type="official")
    def save(row, ledger, **options):
        return import_rows_to_local_storage([row], ledger_type=ledger, storage=store,
                                            confirmed=True, preview_only=False, **options)
    assert save(lock(1), "research")["rows_skipped_duplicate"] == 1
    for _ in range(2):
        assert save(lock(1), "client", dedupe=False)["rows_imported"] == 1
    assert save(lock(2, ledger_type="research"), "official")["rows_imported"] == 1
    report = review_calibration(store.load_rows(), now=NOW)
    assert report["rows"] == 4 and report["scored"] == 1
    assert report["observed"] == 0
    assert report["exclusions"] == {"copy": 2, "ledger": 1}
