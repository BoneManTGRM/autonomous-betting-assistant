"""Offline one-feed scan, settlement, correction and local recovery."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from autonomous_betting_agent import forward_ledger as journal
from autonomous_betting_agent import prospective_evidence as pe

NOW = datetime(2032, 1, 1, tzinfo=timezone.utc)
LIMITS = dict(model_probability_clean=.5, model_market_edge=0, agent_score=50, scanner_strength_score=40)


def stamp(minutes):
    return (NOW + timedelta(minutes=minutes)).isoformat()


def source(**changes):
    return dict({
        "event_id": "one", "event_start_utc": stamp(30), "prediction_timestamp": stamp(-1),
        "home_team": "A", "away_team": "B", "prediction": "A", "sport_key": "basketball_nba",
        "market_type": "h2h", "decimal_price": 2.1, "bookmaker": "Book",
        "model_probability": .01, "model_probability_source": "market_baseline_only",
        "baseline_probability": .01000012, "baseline_timestamp": stamp(-1), "price_timestamp": stamp(-2),
        "api_key": "SECRET", "subscriber": "SECRET", "final_score": "SECRET", "outcome": "win",
    }, **changes)


def capture(path, *rows, passed=(0,)):
    ranked = [dict(LIMITS, _capture_index=i, model_probability_clean=.51 if i == 0 else .02)
              for i in reversed(range(len(rows)))]
    return journal.capture_scan(rows, ranked, set(passed), route="pro_predictor_volume", limits=LIMITS,
                                path=path, now=NOW)


def feed(**changes):
    return dict({
        "id": "one", "sport_key": "basketball_nba", "commence_time": stamp(30), "completed": True,
        "last_update": stamp(180), "home_team": "A", "away_team": "B",
        "scores": [{"name": "A", "score": "101"}, {"name": "B", "score": "98"}],
    }, **changes)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "private" / "observations.sqlite"


def test_full_scan_before_after_ranking_recovery_and_exclusions(db):
    rejected, passed = capture(db, source(), source(prediction="B", price_timestamp=None))
    assert "SECRET" not in json.dumps([passed, rejected])
    assert passed["prediction_id"] != rejected["prediction_id"]
    assert passed["event_id"] == rejected["event_id"]
    assert passed["decision"] == "research" and rejected["decision"] == "excluded"
    assert "below_model_probability_clean" in rejected["rejection_reasons"]
    assert "missing_stale_or_future_price_timestamp" in rejected["quality_issues"]
    assert passed["original_probability"] == .01 and passed["decision_probability"] == .51
    assert passed["baseline_probability"] == .01000012 and passed["calibrated_probability"] is None
    assert passed["promotion_allowed"] is False and not passed["quality_issues"]
    assert db.stat().st_mode & 0o077 == 0
    digest = passed["sha256"]
    passed["original_probability"] = .98
    restored = journal.history(passed["prediction_id"], path=db)
    assert restored["forecast"]["original_probability"] == .01
    assert restored["forecast"]["sha256"] == digest
    assert restored["provider"] == restored["manual"] == []


@pytest.mark.parametrize("values", [
    dict(event_start_utc=stamp(-1)), dict(event_start_utc="2031-01-01"),
    dict(prediction_timestamp=stamp(1)), dict(prediction_timestamp=None),
])
def test_no_retrospective_reconstruction(db, values):
    row, = capture(db, source(**values))
    assert row["decision"] == "excluded"
    assert row["original_probability"] is row["baseline_probability"] is row["decision_probability"] is None
    assert row["quality_issues"]


def test_all_or_nothing_immutable_tables_and_integrity_detection(db):
    with pytest.raises(ValueError):
        capture(db, source(model_probability=[]), source())
    with sqlite3.connect(db) as con:
        assert not con.execute("SELECT * FROM forecasts").fetchall()
    row, = capture(db, source())
    with sqlite3.connect(db) as con:
        for sql in ["UPDATE forecasts SET body='{}'", "DELETE FROM forecasts",
                    "INSERT OR REPLACE INTO forecasts SELECT * FROM forecasts"]:
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql)
        con.execute("DROP TRIGGER prevent_forecasts_UPDATE")
        con.execute("UPDATE forecasts SET body='{}'")
    with pytest.raises(ValueError, match="integrity"):
        journal.history(row["prediction_id"], path=db)


@pytest.mark.parametrize("changes", [
    dict(id="two"), dict(sport_key="other"), dict(home_team="B"), dict(commence_time=stamp(31)),
    dict(completed="false"), dict(completed=False), dict(last_update=stamp(30)), dict(last_update=stamp(245)),
    dict(scores=[{"name": "A", "score": 100}, {"name": "A", "score": 90}]),
    dict(scores=[{"name": "A", "score": 100}, {"name": "B", "score": 100}]),
    dict(scores=[{"name": "A", "score": 101.7}, {"name": "B", "score": 100}]),
])
def test_ambiguous_receipts_never_settle(db, changes):
    row, = capture(db, source())
    later = NOW + timedelta(hours=4)
    assert journal.reconcile_scores([feed(**changes)], path=db, now=later) == 0
    assert journal.reconcile_scores([feed(), feed()], path=db, now=later) == 0
    assert not journal.history(row["prediction_id"], path=db)["provider"]


@pytest.mark.parametrize("changes, grade", [
    ({}, "win"), (dict(prediction="B"), "loss"),
    (dict(market_type="spreads", line_point=-3), "push"),
    (dict(market_type="spreads", line_point=-3.25), None),
    (dict(prediction="Under", market_type="totals", line_point=200), "win"),
    (dict(prediction="Over", market_type="totals", line_point=199), "push"),
])
def test_strict_provider_matching(db, changes, grade):
    row, = capture(db, source(**changes))
    assert journal.reconcile_scores([feed()], path=db, now=NOW + timedelta(hours=4)) == int(grade is not None)
    assert [r["grade"] for r in journal.history(row["prediction_id"], path=db)["provider"]] == ([grade] if grade else [])


def test_provider_corrections_dont_modify_manual_grades_or_duplicate_results(db):
    row, = capture(db, source())
    pid = row["prediction_id"]
    later = NOW + timedelta(hours=4)
    digest = journal.manual_result(pid, "postponed", previous=row["sha256"], now=NOW, path=db)
    journal.manual_result(pid, "half_loss", previous=digest, now=later, path=db)
    with pytest.raises(ValueError):
        journal.manual_result(pid, "win", previous=digest, now=later, path=db)
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(lambda _: journal.reconcile_scores([feed()], now=later, path=db), range(3))) == 1
    corrected = feed(last_update=stamp(200), scores=[dict(name="A", score=90), dict(name="B", score=98)])
    assert journal.reconcile_scores([corrected], now=later, path=db) == 1
    assert journal.reconcile_scores([feed()], now=later, path=db) == 0
    with sqlite3.connect(db) as con:
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT OR REPLACE INTO results SELECT * FROM results")
    snapshot = journal.history(pid, path=db)
    assert snapshot["forecast"] == row
    assert [r["grade"] for r in snapshot["manual"]] == ["postponed", "half_loss"]
    assert [r["grade"] for r in snapshot["provider"]] == ["win", "loss"]
    assert snapshot["provider"][1]["previous"] == snapshot["provider"][0]["sha256"]
    assert not any(r["independently_verified"] for r in snapshot["provider"])


def test_parlay_and_ordered_chain_references_remain_separate(db):
    late, early = capture(db, source(), source(event_id="two", event_start_utc=stamp(90)))
    ids = [early["prediction_id"], late["prediction_id"]]
    options = dict(path=db, now=NOW, model_version="test-v1")
    chain = journal.record_ticket("chain", ids, **options)
    parlay = journal.record_ticket("parlay", ids, price=4.1, **options)
    assert chain["prediction_id"] != parlay["prediction_id"]
    for ticket in [parlay, chain]:
        assert ticket["leg_digests"] == [early["sha256"], late["sha256"]]
        assert ticket["decision"] == "research"
    with pytest.raises(ValueError):
        journal.record_ticket("chain", ids[::-1], **options)
    with pytest.raises(ValueError):
        journal.record_ticket("chain", ids, price=4.2, **options)
    with pytest.raises(ValueError):
        journal.record_ticket("parlay", [ids[0], ids[0]], **options)
    with pytest.raises(ValueError):
        journal.record_ticket("parlay", ids, **dict(options, now=NOW + timedelta(minutes=40)))


@pytest.mark.parametrize("grade", ["push", "void", "postponed", "cancelled", "half_win", "half_loss"])
def test_packet_nonbinary_settlement_is_reported_and_never_counted_as_a_win(grade):
    template = pe.preparation_template()
    template["protocol"] = {field: "test" for field in pe.PROTOCOL_FIELDS}
    row = template["predictions"][0]
    row.update({field: "test" for field in pe.PREDICTION_TEXT_FIELDS})
    row.update({field: stamp(-1) for field in pe.PREDICTION_TIME_FIELDS})
    row.update(event_start=stamp(60), raw_model_probability=.65, baseline_probability=.62, decimal_odds=1.7)
    packet = pe.prepare_packet(json.dumps(template), now=NOW)
    receipt = {field: "test" for field in pe.RECEIPT_FIELDS}
    receipt.update(pe.receipt_template(packet, now=NOW)[0])
    early = grade in ("postponed", "cancelled")
    receipt.update(result_status=grade, result_available_at=stamp(10 if early else 180),
                   source_observed_at=stamp(190), verified_at=stamp(200), source_sha256="1"*64,
                   source_url="https://example.invalid/result", source_final_status=grade if early else "final",
                   verifier_reference="test", settlement_explanation="test")
    report = pe.review_packet(json.dumps(packet), json.dumps([receipt]), now=NOW + timedelta(hours=4))
    assert report["cohort"][0]["status"] == "supplied_" + grade
    assert report["authenticated_rows"] == report["supplied_wins"] == report["supplied_losses"] == 0


def test_existing_authorized_score_sync_reuses_feed_and_never_discloses_journal(monkeypatch, db):
    import pandas as pd
    from autonomous_betting_agent import full_auto_update as sync

    row, = capture(db, source())
    monkeypatch.setattr(journal, "default_path", lambda: db)
    monkeypatch.setattr(journal, "_now", lambda now: NOW + timedelta(hours=4))
    calls = []
    monkeypatch.setattr(sync, "_get_json", lambda *a: calls.append(a[0]) or [feed()])
    monkeypatch.setattr(sync, "fetch_espn_completed_scores", lambda *a, **kw: pd.DataFrame())
    _, stats = sync.fetch_completed_scores_for_ledger([], api_key="SECRET", sport_key="basketball_nba")
    assert calls == ["/v4/sports/basketball_nba/scores/"]
    assert stats[0]["forward_journal"] == "processed"
    assert "SECRET" not in str(stats) and row["prediction_id"] not in str(stats)
    assert journal.history(row["prediction_id"], path=db)["provider"][0]["grade"] == "win"


@pytest.mark.parametrize("changes", [
    dict(completed="false"), dict(completed="true"), dict(completed=1),
    dict(scores=[dict(name="A", score=11.5), dict(name="B", score=1)]),
    dict(scores=[dict(name="A", score=11), dict(name="A", score=1)]),
    dict(scores=[dict(name="A", score=True), dict(name="B", score=1)]),
    dict(scores=[dict(name="A", score=float("inf")), dict(name="B", score=1)]),
])
def test_no_truncation_or_ambiguous_provider_finals(changes):
    from autonomous_betting_agent.auto_result_grading_tools import odds_scores_to_result_frame
    from autonomous_betting_agent.result_grading_v2 import odds_scores_to_result_frame_v2

    for reader in (odds_scores_to_result_frame, odds_scores_to_result_frame_v2):
        assert reader([feed(**changes)]).empty


def test_tied_score_is_not_a_void_on_totals_and_ambiguous_for_moneyline():
    from autonomous_betting_agent.result_grading_v2 import grade_pick, odds_scores_to_result_frame_v2

    tied = feed(scores=[dict(name="A", score=2), dict(name="B", score=2)])
    result = odds_scores_to_result_frame_v2([tied]).iloc[0].to_dict()
    assert grade_pick(source(market_type="totals", prediction="Over", line_point=3.5), result) == "win"
    assert grade_pick(source(market_type="totals", prediction="Over", line_point=3.75), result) == "pending"
    assert grade_pick(source(), result) == "pending"


@pytest.mark.parametrize("changes", [dict(id="two"), dict(commence_time=stamp(31)), dict(home_team="Alt")])
def test_legacy_sync_requires_exact_fixture_even_with_low_match_threshold(changes):
    import pandas as pd
    from autonomous_betting_agent.auto_result_sync import apply_fuzzy_result_updates
    from autonomous_betting_agent.auto_result_grading_tools import odds_scores_to_result_frame

    rows = pd.DataFrame([dict(event_id="one", event_start_utc=stamp(30), locked_at_utc=stamp(-5), proof_id="key",
        event="B at A", sport="Basketball", sport_key="basketball_nba", market_type="h2h", prediction="A",
        result_status="pending", decimal_price=1.7, stake_units=1)])
    _, stats = apply_fuzzy_result_updates(rows, odds_scores_to_result_frame([feed(**changes)]), threshold=0)
    assert stats["updated_rows"] == 0


def test_summary_never_pools_channels_or_counts_same_event_twice(db):
    second, first = capture(db, source(), source(prediction="B"))
    capture(db, source(event_id="one", prediction="B"))
    capture(db, source(event_id="two", baseline_timestamp=stamp(-8)))
    later = NOW + timedelta(hours=4)
    journal.manual_result(first["prediction_id"], "loss", previous=first["sha256"], now=later, path=db)
    assert journal.reconcile_scores([feed()], now=later, path=db) == 3
    summary = journal.observation_summary(path=db)
    assert not summary["independently_verified"]
    straight = summary["kinds"]["straight"]
    assert straight["observations"] == 4
    assert straight["filter_exclusions"] == 1
    assert straight["overlaps"] == 2 and straight["invalid"] == 1
    assert straight["provider"] == {"win": 1} and straight["manual"] == {"loss": 1}
    assert summary["kinds"]["chain"]["observations"] == summary["kinds"]["parlay"]["observations"] == 0
