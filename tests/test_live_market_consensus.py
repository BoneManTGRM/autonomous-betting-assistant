"""Synthetic provider snapshots exercise the same market calculations as Pro Predictor."""
import pytest

from autonomous_betting_agent import live_odds
from autonomous_betting_agent.market_snapshots import event_snapshot_rows


def market(kind, *quotes):
    return {"key": kind, "outcomes": [
        {"name": name, "price": price, **({"point": point[0]} if point else {})}
        for name, price, *point in quotes
    ]}


def book(key, *markets):
    return {"key": key, "title": f"Book {key}", "markets": list(markets)}


def event(*books):
    return {
        "id": "synthetic-event", "sport_key": "synthetic",
        "home_team": "Home", "away_team": "Away",
        "commence_time": "2099-01-01T12:00:00Z", "bookmakers": list(books),
    }


def test_scan_removes_each_books_margin_before_averaging(monkeypatch):
    first = book("A", market("h2h", ("Home", 1.5), ("Away", 2.5)))
    second = book("B", market("h2h", ("away ", 1.8), (" HOME", 2.0)))
    partial = book("C", market("h2h", ("Home", 9.0)))
    wrong = book("D", market("h2h", ("Home", 9.5), ("Other", 1.25)))
    payload = event(first, second, first, partial, wrong)
    monkeypatch.setattr(live_odds, "fetch_odds", lambda *a, **kw: [payload])
    summary, = live_odds.scan_market("unused", "synthetic", learned_state_path=None)
    home, away = summary.outcomes
    assert summary.bookmaker_count == home.source_count == away.source_count == 2
    assert summary.favorite == home.name == "Home"
    assert home.best_bookmaker == "Book B" and home.best_price == 2
    assert home.worst_price == 1.5 and home.average_price == 1.75
    assert home.raw_probability == pytest.approx((1/1.5 + 1/2) / 2)
    assert home.normalized_probability == pytest.approx((2.5/4 + 1.8/3.8) / 2)
    assert home.normalized_probability + away.normalized_probability == pytest.approx(1)
    assert summary.market_overround == pytest.approx((1/1.5 + 1/2.5 + 1/1.8 + 1/2) / 2 - 1)


def test_three_way_does_not_borrow_two_way_prices_or_count_partial_draw_books():
    summary = live_odds.summarize_event(event(
        book("A", market("h2h", ("Home", 2), ("Draw", 3), ("Away", 4))),
        book("B", market("h2h", ("Home", 3), ("Away", 5))),
        book("C", market("h2h", ("Away", 6), ("Draw", 7))),
    ))
    rows = {o.name: o for o in summary.outcomes}
    assert {o.source_count for o in rows.values()} == {1}
    assert rows["Home"].best_price == 2
    assert rows["Draw"].normalized_probability == pytest.approx(4/13)
    assert sum(o.normalized_probability for o in rows.values()) == pytest.approx(1)


def test_exact_spread_and_total_contracts_have_separate_probabilities_and_margins():
    summary = live_odds.summarize_event(event(
        book("A", market("h2h", ("Home", 1.5), ("Away", 2.5)),
             market("spreads", ("Home", 1.9, -3.5), ("Away", 1.9, 3.5)),
             market("totals", ("Under", 2, 221), ("Over", 2, 221),
                    ("Over", 1.5, 220), ("Under", 2.5, 220))),
        book("B", market("spreads", ("Home", 4, 3.5), ("Away", 1.25, -3.5)),
             market("totals", ("Over", 9, 221), ("Under", 1.2, 220))),
    ))
    rows = {o.name: o for o in summary.outcomes}
    assert len(rows) == 10
    assert rows["Point spread: Home -3.5"].normalized_probability == pytest.approx(.5)
    assert rows["Point spread: Away +3.5"].normalized_probability == pytest.approx(.5)
    assert rows["Point spread: Home +3.5"].normalized_probability == pytest.approx(1.25/5.25)
    assert rows["Game total: Over 220"].normalized_probability == pytest.approx(2.5/4)
    assert rows["Game total: Over 221"].best_price == 2
    assert all(line.source_count == 1 for line in [*summary.totals, *summary.spreads])
    snapshots = {row["outcome"]: row for row in event_snapshot_rows(summary)}
    assert snapshots["Point spread: Home -3.5"]["market_overround"] == pytest.approx(2/1.9 - 1)
    assert snapshots["Game total: Over 221"]["market_overround"] == 0


@pytest.mark.parametrize("bad", [
    market("h2h", ("Home", 2), ("Other", 2)),
    market("h2h", ("Home", 2), ("Away", 2), ("Home", 3)),
    market("h2h", ("Home", 2), ("Away", float("inf"))),
    market("h2h", ("Home", 2), ("Away", 2), ("Draw", None)),
    market("spreads", ("Home", 2, 3), ("Away", 2, 3)),
    market("spreads", ("Home", 2, -3), ("Away", 2, 3.5)),
    market("totals", ("Over", 2), ("Under", 2)),
    market("totals", ("Over", 2, 8), ("Under", 2, 8.5)),
    market("totals", ("Over", 2, 8), ("Under", "NaN", 8)),
    market("totals", ("Over", 2, "inf"), ("Under", 2, "inf")),
])
def test_incomplete_or_ambiguous_quotes_never_create_candidates(bad):
    assert live_odds.summarize_event(event(book("A", bad))) is None


def test_no_synthetic_book_from_complementary_fragments_or_conflicting_duplicates():
    home = market("h2h", ("Home", 2))
    away = market("h2h", ("Away", 2))
    first = market("h2h", ("Home", 2), ("Away", 2))
    second = market("h2h", ("Home", 3), ("Away", 1.5))
    for books in [(book("A", home), book("B", away)), (book("A", home, away),),
                  (book("A", first), book("a", second))]:
        assert live_odds.summarize_event(event(*books)) is None


def test_diagnostic_scan_filters_on_the_exact_line_and_stays_research_only(monkeypatch):
    from datetime import date
    from autonomous_betting_agent import adaptive_learning
    from autonomous_betting_agent.pro_predictor_runtime_min import _add_scores, _rows_from_events

    monkeypatch.setattr(adaptive_learning, "load_pattern_index", lambda *a: {})
    monkeypatch.setattr(adaptive_learning, "learning_drift_summary", lambda *a: {})
    summary = live_odds.summarize_event(event(
        book("A", market("h2h", ("Home", 1.5), ("Away", 2.5)),
             market("totals", ("Over", 2, 221), ("Under", 2, 221))),
        book("B", market("totals", ("Over", 2, 221), ("Under", 2, 221))),
    ))
    rows = _rows_from_events([summary], latest_event_date=date(2099, 1, 2), min_books=2)
    assert list(rows["market_type"]) == ["totals", "totals"]
    assert (rows["market_overround"] == 0).all()
    assert (rows["market_probability"] == .5).all()
    assert (rows["model_market_edge"] == 0).all()
    scored = _add_scores(rows, strong_edge=.04)
    assert (scored["model_probability_source"] == "market_baseline_only").all()
    assert not scored[["lock_ready", "sports_analysis_supported", "odds_verified"]].any().any()
    assert (scored[["recommended_stake_units", "suggested_stake_units"]] == 0).all().all()


def test_volume_uses_current_price_and_never_borrows_stale_implied_values():
    # Isolate the pure helpers without executing the page's Streamlit UI.
    import ast
    from pathlib import Path
    import pandas as pd

    source = Path(__file__).resolve().parents[1] / "pages/pro_predictor_volume.py"
    helpers = {"_num", "_prob_series", "_implied_from_price", "_recompute_learned_probability_edge"}
    nodes = [node for node in ast.parse(source.read_text()).body
             if isinstance(node, ast.FunctionDef) and node.name in helpers]
    namespace = {"pd": pd}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), namespace)
    frame = pd.DataFrame({
        "decimal_price": [2.0, float("inf"), 1, None, 1.8],
        "market_implied_probability": 0.25, "market_probability": .53,
        "raw_market_probability": .56, "learned_model_probability": [.6, .6, .6, .6, float("inf")],
        "sports_analysis_supported": True, "odds_verified": True, "lock_ready": True,
    })
    result = namespace["_recompute_learned_probability_edge"](frame)
    assert result.loc[0, "market_implied_probability"] == .5
    assert result.loc[0, "model_market_edge"] == .1
    assert result.loc[0, "expected_value_per_unit"] == .2
    assert (result["market_probability"] == .53).all()
    assert (result["raw_market_probability"] == .56).all()
    assert result.loc[1:3, "market_implied_probability"].isna().all()
    assert result.loc[1:, ["model_market_edge", "expected_value_per_unit"]].isna().all().all()
    assert not result[["lock_ready", "odds_verified", "sports_analysis_supported"]].any().any()


def test_extreme_quotes_are_not_floored_to_an_artificial_one_percent_chance():
    from datetime import date
    from autonomous_betting_agent.pro_predictor_runtime_min import _rows_from_events

    summary = live_odds.summarize_event(event(book("A", market("h2h", ("Home", 1.005), ("Away", 200)))))
    rows = _rows_from_events([summary], latest_event_date=date(2099, 1, 2), min_books=1)
    assert rows["market_probability"].min() < .01
    assert (rows["market_probability"] == rows["model_probability"]).all()


def test_diagnostic_handoff_does_not_copy_research_rows_into_another_workspace(monkeypatch):
    from types import SimpleNamespace
    import pandas as pd
    from autonomous_betting_agent import pro_predictor_runtime_min as diagnostic

    state = {"aba_test_window_id": "synthetic_workspace"}
    monkeypatch.setattr(diagnostic, "st", SimpleNamespace(session_state=state))
    saved = []
    monkeypatch.setattr(diagnostic, "save_held_rows", lambda key, rows, workspace: saved.append(workspace))
    rows = pd.DataFrame([{"event_id": "synthetic"}])
    diagnostic._persist(rows, rows, rows)
    assert saved == ["synthetic_workspace"] * 3
    assert state["pro_predictor_latest_workspace_id"] == "synthetic_workspace"
