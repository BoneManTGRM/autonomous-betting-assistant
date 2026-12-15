"""Synthetic soccer research fixtures. These do not measure predictive performance."""
from datetime import date, timedelta
import json
import math

import pytest

from autonomous_betting_agent.soccer_shadow import evaluate_soccer_shadow, forecast_fixture

DAY = date(2025, 7, 14)


def game(offset, home, away, h=2, a=1, **changes):
    return {
        "Div": "E0", "Date": (DAY + timedelta(days=offset)).strftime("%d/%m/%Y"),
        "HomeTeam": home, "AwayTeam": away, "FTHG": str(h), "FTAG": str(a),
        "FTR": "H" if h > a else "A" if a > h else "D",
        "B365H": "2.0", "B365D": "3.3", "B365A": "3.4", **changes,
    }


def history(n=50):
    return [game(-20-i, f"H{i}", f"A{i}") for i in range(n)]


def replay(rows, **options):
    return evaluate_soccer_shadow(rows, league="E0", start=DAY, **options)


def forecast(rows):
    return forecast_fixture(rows, league="E0", date=DAY.isoformat(), home_team="New", away_team="Promoted")


def test_venue_shrinkage_and_complete_grid_against_independent_poisson_reference():
    rows = history(30) + [game(-80-i, "Host", f"B{i}", 3, 2) for i in range(10)]
    rows += [game(-100-i, f"C{i}", "Visitor", 4, 2) for i in range(10)]
    # League means 2.6 and 1.4. Each known team contributes ten venue-specific games.
    x = (30 + 26) / 20 * ((40 + 26) / 20) / 2.6
    y = (20 + 14) / 20 * ((20 + 14) / 20) / 1.4
    result = replay(rows + [game(0, "HOST", "Visitor", 0, 0)])
    record, = result["forecasts"]
    assert not result["exclusions"]
    assert record["home_xg"] == pytest.approx(x)
    assert record["away_xg"] == pytest.approx(y)
    expected = dict.fromkeys("HDA", 0.)
    for i in range(45):
        for j in range(45):
            expected["H" if i > j else "A" if i < j else "D"] += (
                math.exp(-x - y) * x**i * y**j / math.factorial(i) / math.factorial(j))
    assert record["model"] == pytest.approx(expected, abs=1e-7)
    assert sum(record["model"].values()) == pytest.approx(1.)
    assert record["actual"] == "D"
    total = sum(1 / odd for odd in (2., 3.3, 3.4))
    assert record["market"] == pytest.approx({k: (1 / odd) / total for k, odd in zip("HDA", (2., 3.3, 3.4))})
    assert result["research_only"] and not result["promotion_allowed"]
    json.dumps(result, allow_nan=False)


def test_new_teams_no_prices_or_future_labels_needed_and_replay_parity():
    rows = [{k: v for k, v in r.items() if not k.startswith("B365")} for r in history()]
    result = forecast(rows)
    assert result["history_games"] == 50 and result["home_xg"] == 2 and result["away_xg"] == 1
    assert not set(result).intersection({"actual", "market", "odds"})
    assert result["research_only"] and not result["promotion_allowed"]
    archived, = replay(rows + [game(0, "New", "Promoted", 1, 4)])["forecasts"]
    assert archived["actual"] == "A"
    assert result == {k: archived[k] for k in result}


def test_rolling_window_and_embargo_are_closed_at_both_boundaries():
    rows = history(48) + [game(-365, "Old", "Valid"), game(-7, "Recent", "Valid")]
    shock = [game(d, "New", "Promoted", 9, 0) for d in (-366, -6, -1)]
    record = forecast(rows)
    assert record == forecast(rows + shock)
    assert record["history_games"] == 50
    assert record["latest_history_date"] == (DAY - timedelta(days=7)).isoformat()
    with pytest.raises(ValueError, match="insufficient_history"):
        forecast(rows[:-1] + shock)


def test_changing_day_of_or_future_scores_and_any_price_cannot_change_current_model():
    rows = history()
    target = game(0, "A", "B")
    sample = rows + [game(1, "B", "A"), target, game(0, "C", "D")]
    assert replay(sample) == replay(reversed(sample))
    result = replay(sample, end=DAY.isoformat())
    altered = replay([dict(r, B365H=25) for r in rows] + [
        game(0, "A", "B", 0, 8, B365D="5"), game(0, "C", "D", 8, 8), game(1, "B", "A", 8, 0)])
    assert [r["date"] for r in result["forecasts"]] == [DAY.isoformat()] * 2
    assert [r["model"] for r in result["forecasts"]] == [r["model"] for r in altered["forecasts"][:2]]
    assert result["forecasts"][0]["market"] != altered["forecasts"][0]["market"]


def test_duplicate_fixture_cannot_make_49_games_sufficient_or_inflate_scored_count():
    rows, target = history(49), game(0, "New", "Promoted")
    result = replay(rows + [dict(rows[0]), target])
    assert not result["forecasts"]
    assert {r["reason"] for r in result["exclusions"]} == {"insufficient_history", "duplicate_fixture"}
    rows = history()
    one, = replay(rows + [target, dict(target)])["forecasts"]
    assert one["history_games"] == 50
    for other in (game(0, "New", "Promoted", 1, 1), game(0, "promoted", "new")):
        conflict = replay(rows + [other, target])
        assert not conflict["forecasts"] and len(conflict["exclusions"]) == 2
        assert all(r["reason"] == "conflicting_fixture" for r in conflict["exclusions"])


@pytest.mark.parametrize("bad", ["", "0", "1", "-150", "+150", "inf", "nan", "1,7", "67%"])
def test_price_exclusion_does_not_condition_the_training_results_on_market_coverage(bad):
    rows = history() + [game(0, "New", "Promoted", B365H=bad), game(7, "Next", "Game")]
    result = replay(rows)
    assert result["exclusions"][0]["reason"] == "invalid_or_conflicting_odds"
    valid, = result["forecasts"]
    assert valid["history_games"] == 51 and valid["latest_history_date"] == DAY.isoformat()


@pytest.mark.parametrize(("change", "reason"), [
    (dict(FTR="D"), "inconsistent_result"), (dict(FTHG=-1), "invalid_goals"),
    (dict(FTAG=1.5), "invalid_goals"), (dict(Date="02/30/2025"), "invalid_date"),
    (dict(Div="Other"), "wrong_league"), (dict(HomeTeam="B"), "invalid_teams"),
])
def test_bad_inputs_never_fill_a_training_gap(change, reason):
    result = replay(history(49) + [game(-9, "A", "B", **change), game(0, "Next", "Game")])
    assert not result["forecasts"]
    assert {e["reason"] for e in result["exclusions"]} == {reason, "insufficient_history"}


@pytest.mark.parametrize("day", [0, 1, 365])
def test_prospective_call_rejects_contemporaneous_and_future_results(day):
    with pytest.raises(ValueError, match="history_requires_valid_prior_dates"):
        forecast(history() + [game(day, "C", "D")])


def test_invalid_windows_degenerate_means_and_truncated_tails_fail_closed():
    with pytest.raises(ValueError, match="invalid_evaluation_window"):
        replay([], end=DAY - timedelta(days=1))
    with pytest.raises(ValueError, match="zero_league_mean"):
        forecast([dict(r, FTAG=0) for r in history()])
    with pytest.raises(ValueError, match="incomplete_score_grid"):
        forecast([dict(r, FTHG=15) for r in history()])


def test_conflicts_are_order_invariant_and_prices_have_no_effect_on_later_training():
    copies = [game(0, "New", "Promoted"), game(0, "New", "Promoted", B365D="4.1")]
    rows = history() + copies + [game(7, "Next", "Game")]
    result = replay(rows)
    assert result == replay(reversed(rows))
    assert result["forecasts"][0]["history_games"] == 51
    assert {r["reason"] for r in result["exclusions"]} == {"invalid_or_conflicting_odds", "duplicate_fixture"}
    copies[0]["FTR"] = "D"
    copies[1]["FTHG"] = "9" * 500
    assert replay(rows) == replay(reversed(rows))
    assert replay(rows)["forecasts"][0]["history_games"] == 50


def test_bad_data_shape_explicitly_rejected():
    with pytest.raises(ValueError, match="expected_football_data_rows"):
        replay(["not-a-mapping"])


def test_second_opponent_or_unicode_alias_cannot_create_a_fiftieth_game():
    rows = history(48) + [game(-90, "Équipe", "B")]
    for away in ("B", "C"):
        with pytest.raises(ValueError, match="insufficient_history"):
            forecast(rows + [game(-90, "E\u0301quipe", away)])
