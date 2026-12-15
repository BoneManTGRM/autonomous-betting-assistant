"""Exercise actual provider normalization, private receipts, session boundaries and reruns."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import forward_ledger as ledger, forward_session as session
from autonomous_betting_agent.live_odds import summarize_event
from tests.test_prediction_scan_safety import scan, predictor, run_scan

LIMITS = dict(model_probability_clean=.5, model_market_edge=0, agent_score=50, scanner_strength_score=40)
ROUTE = "pro_predictor"


def snapshot(now, i=1, book="Example", *, age=1):
    return summarize_event({
        "id": str(i), "sport_key": "example", "sport_title": "Example",
        "commence_time": (now + timedelta(minutes=15*i)).isoformat(),
        "home_team": f"North {i}", "away_team": f"South {i}",
        "bookmakers": [{"key": book, "title": book, "markets": [
            {"key": "h2h", "last_update": (now - timedelta(seconds=age)).isoformat(),
             "outcomes": [{"name": f"North {i}", "price": 1.52}, {"name": f"South {i}", "price": 3.0}]}]}]
    }, now=now)


def source(now, i, book):
    event = snapshot(now, i, book)
    pick = event.outcomes[0]
    return dict(event_id=event.event_id, sport_key=event.sport_key, home_team=event.home_team,
                away_team=event.away_team, event_start_utc=event.commence_time,
                market_type="h2h", prediction=pick.name, bookmaker=book, decimal_price=pick.best_price,
                model_probability=pick.normalized_probability, prediction_timestamp=now.isoformat(),
                price_timestamp=pick.price_timestamp, baseline_probability=pick.normalized_probability,
                baseline_timestamp=pick.baseline_timestamp, baseline_components_json=pick.baseline_components_json)


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    path = tmp_path / "private.sqlite"
    monkeypatch.setattr(ledger, "default_path", lambda: path)
    now = datetime.now(timezone.utc)
    sources = [source(now, i, book) for i, book in [(2, "Example"), (1, "Example"), (3, "Other"), (4, "Other")]]
    ranked = [dict(_capture_index=i, model_probability_clean=.6) for i in range(len(sources))]
    rows = ledger.capture_scan(sources, ranked, {0, 1, 2}, route=ROUTE, limits=LIMITS, now=now)
    assert not any(r["quality_issues"] for r in rows)
    state = {}
    session.remember_scan(state, rows)
    return now, rows, state


@pytest.mark.parametrize("kind", ["chain", "parlay"])
def test_links_frozen_observations_without_made_up_ticket_odds(prepared, kind):
    clock, rows, state = prepared
    first = session.save_plan(state, ROUTE, kind, [0, 1], now=clock)
    assert first == session.save_plan(state, ROUTE, kind, [1, 0], now=clock)
    assert first["leg_ids"] == [rows[1]["prediction_id"], rows[0]["prediction_id"]]
    assert first["decimal_price"] is first["original_probability"] is None
    assert not first["promotion_allowed"]
    assert ledger.observation_summary()["kinds"][kind]["observations"] == 1


@pytest.mark.parametrize('positions', [[0, 0], [0, 2], [1, 3], [-1, 0], [0, 4], [1]])
def test_invalid_selection_or_wrong_book_cannot_create_ticket(prepared, positions):
    clock, _, state = prepared
    with pytest.raises(ValueError):
        session.save_plan(state, ROUTE, "parlay", positions, now=clock)
    assert session.PLANS not in state


def test_no_stale_or_modified_plan(prepared):
    clock, rows, state = prepared
    with pytest.raises(ValueError):
        session.save_plan(state, ROUTE, "chain", [1, 0], now=clock + timedelta(seconds=300))
    rows[0]["event_id"] = "modified"
    assert session.current_scan(state, ROUTE)[0]["event_id"] != "modified"
    session.remember_scan(state, rows)
    with pytest.raises(ValueError):
        session.save_plan(state, ROUTE, "chain", [1, 0], now=clock)


@pytest.mark.parametrize('change', ['aba_test_window_id', 'local_user_id', 'route'])
def test_workspace_user_and_route_changes_drop_downloads(prepared, change):
    clock, _, state = prepared
    session.save_plan(state, ROUTE, "chain", [1, 0], now=clock)
    state[change] = "other"
    assert session.current_scan(state, ROUTE if change != "route" else "pro_predictor_volume") == []
    assert session.PLANS not in state and session.SCAN not in state


@pytest.mark.parametrize("lang", ["en", "es"])
def test_streamlit_plan_registration_and_isolation(prepared, lang):
    _, _, state = prepared
    app = AppTest.from_string(f"""
from autonomous_betting_agent.forward_session import render_session
render_session("pro_predictor", "{lang}")
""")
    app.session_state[session.SCAN] = state[session.SCAN]
    app.run()
    assert not app.exception and len(app.multiselect) == 1
    app.multiselect[0].set_value([0, 1]).run()
    app.button[0].click().run()
    assert not app.exception and not app.warning
    assert len(app.get("download_button")) == 2
    app.session_state["local_user_id"] = "other_user"
    app.run()
    assert not app.exception and not app.get("download_button")


@pytest.mark.parametrize("route", [ROUTE, "pro_predictor_volume"])
def test_private_components_not_in_handoff_and_abstentions_survive(scan, route):
    events, saves = scan
    now = datetime.now(timezone.utc)
    events[:] = [snapshot(now)]
    app = predictor(route)
    next(x for x in app.number_input if x.label == "Minimum books").set_value(2)
    run_scan(app)
    assert not saves
    journal = json.loads(app.session_state[session.SCAN][1])
    assert len(journal) == 2 and all(r["rejection_reasons"] == ["min_books"] for r in journal)
    assert all(r["decision"] == "excluded" and r["original_probability"] is None for r in journal)
    assert ledger.observation_summary()["kinds"]["straight"]["unique_observations"] == 0
    app.run()
    assert any('aba_scan_journal' in b.proto.id for b in app.get('download_button'))


def test_exclusion_failure_rolls_back_batch(prepared):
    now, _, _ = prepared
    with pytest.raises(ValueError):
        ledger.capture_scan([], [], set(), route=ROUTE, limits=LIMITS, now=now, excluded=[
            dict(reason="min_books", event_id="a"), dict(reason="unknown")
        ])
    with sqlite3.connect(ledger.default_path()) as db:
        assert db.execute("SELECT COUNT(*) FROM forecasts").fetchone() == (4,)


def test_three_way_draw_and_late_two_way_result_do_not_mix(tmp_path):
    path = tmp_path / "test.db"
    now = datetime.now(timezone.utc)
    one = source(now, 1, "Example")
    event = dict(id="1", sport_key="example", commence_time=one["event_start_utc"],
                 home_team=one["home_team"], away_team=one["away_team"])
    parsed = summarize_event(dict(event, bookmakers=[dict(key="Example", title="Example", markets=[
        dict(key="h2h", last_update=one["price_timestamp"], outcomes=[
            dict(name=name, price=3.0) for name in (one["home_team"], one["away_team"], "Draw")
        ])])]), now=now)
    rows = [one] + [dict(one, prediction=item.name, decimal_price=item.best_price,
                          baseline_probability=item.normalized_probability,
                          baseline_components_json=item.baseline_components_json)
                    for item in parsed.outcomes]
    journal = ledger.capture_scan(rows, [dict(LIMITS, _capture_index=i) for i in range(4)], set(range(4)),
                                  route=ROUTE, limits=LIMITS, path=path, now=now)
    assert [r["market_sides"] for r in journal] == [2, 3, 3, 3]
    assert journal[0]["market_id"] != journal[1]["market_id"]
    update, later = now + timedelta(hours=3), now + timedelta(hours=4)
    tie = dict(event, completed=True, last_update=update.isoformat(), scores=[
        dict(name=one["home_team"], score=1), dict(name=one["away_team"], score=1)])
    assert ledger.reconcile_scores([tie], now=later, path=path) == 0
    delayed = dict(tie, last_update=(update - timedelta(minutes=1)).isoformat(),
                   scores=[dict(name=one["home_team"], score=2), dict(name=one["away_team"], score=1)])
    assert ledger.reconcile_scores([delayed], now=later, path=path) == 0
    final = dict(tie, score_period="regulation", last_update=(update + timedelta(minutes=1)).isoformat())
    assert ledger.reconcile_scores([final], now=later, path=path) == 3
    assert not ledger.history(journal[0]["prediction_id"], path=path)["provider"]
    for row in journal[1:]:
        history = ledger.history(row["prediction_id"], path=path)
        assert history["provider"][-1]["grade"] == ("win" if row["prediction"] == "Draw" else "loss")


def test_plan_rechecks_price_after_waiting_for_write_lock(prepared, monkeypatch):
    clock, _, state = prepared
    monkeypatch.setattr(session, "_now", lambda _: clock)
    monkeypatch.setattr(ledger, "_now", lambda supplied: supplied or clock + timedelta(seconds=301))
    with pytest.raises(ValueError, match="expired"):
        session.save_plan(state, ROUTE, "parlay", [0, 1])
    assert session.PLANS not in state


def test_handoff_excludes_private_consensus_receipts(scan):
    events, saves = scan
    run_scan(predictor(ROUTE))
    assert len(saves) == 3
    for _, frame, _ in saves:
        assert "baseline_components_json" not in frame
        assert "prediction_id" not in frame


def test_large_journal_split_keeps_every_observation_without_retaining_book_prices(prepared, monkeypatch):
    _, rows, state = prepared
    monkeypatch.setattr(session, 'PAGE_BYTES', 2000)
    session.remember_scan(state, rows[::-1])
    _, body, batch, parts = state[session.SCAN]
    assert body is None and len(parts) == 4
    assert [r for p in range(4) for r in session.current_scan(state, ROUTE, p)] == rows
    state[session.SCAN] = (state[session.SCAN][0], None, batch, [(1, 2, parts[0][2])])
    with pytest.raises(ValueError, match="Changed journal part"):
        session.current_scan(state, ROUTE)
    state['local_user_id'] = 'other'
    assert session.current_scan(state, ROUTE) == []
