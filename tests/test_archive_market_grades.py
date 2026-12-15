"""Exact score arithmetic for the market descriptions emitted by Odds Lock."""
import pytest

from autonomous_betting_agent.result_grading_v2 import grade_pick, market_kind


def ireland(home=1, away=1):
    return dict(home_team="Derry City", away_team="Shamrock Rovers", home_score=home, away_score=away)


@pytest.mark.parametrize("label, line, expected", [
    ("Point spread: Shamrock Rovers +0", 0, "void"),
    ("Point spread: Derry City +0.5", .5, "win"),
    ("Point spread: Shamrock Rovers -1.5", -1.5, "loss"),
    ("Shamrock Rovers +0", 0, "void"),
    ("Point spread: Shamrock Rovers +0.25", .25, "pending"),
    ("Point spread: Shamrock Rovers +1.5", -.5, "pending"),
    ("Point spread: Sligo Rovers +1.5", 1.5, "pending"),
    ("Point spread: Shamrock Rovers", 1.5, "pending"),
    ("Game total: Over 1.5", 1.5, "pending"),
])
def test_original_spread_labels_require_exact_team_and_line(label, line, expected):
    record = dict(market_type="spreads", prediction=label, line_point=line)
    assert grade_pick(record, ireland()) == expected


@pytest.mark.parametrize("name", ["Shamrock Rovers", "Sligo Rovers", "Oklahoma City Thunder", "Vancouver"])
def test_team_substrings_are_not_totals(name):
    record = dict(market_type="h2h", prediction=name)
    assert market_kind(record) == "h2h"
    assert grade_pick(record, dict(ireland(0, 1), away_team=name, winner=name)) == "win"


@pytest.mark.parametrize("label, expected", [
    ("Game total: Over 2.5", "loss"), ("Game total: Under 2.5", "win"),
    ("Over", "loss"), ("Under", "win"), ("Over 3.5", "pending"),
    ("Over / Under 2.5", "pending"), ("Point spread: Shamrock Rovers +2.5", "pending"),
    ("Rovers", "pending"), ("Team total: Over 2.5", "pending"),
])
def test_full_game_total_requires_an_unambiguous_direction_and_matching_line(label, expected):
    assert grade_pick(dict(market_type="totals", prediction=label, line_point=2.5), ireland()) == expected


@pytest.mark.parametrize("market", ["team_total", "first_half_total", "player_totals", "h2h"])
def test_full_game_scores_do_not_grade_other_contracts(market):
    assert grade_pick(dict(market_type=market, prediction="Over 2.5", line_point=2.5), ireland()) == "pending"


@pytest.mark.parametrize("state", [
    {"event_status": "in_progress"}, {"status": "live"}, {"completed": False},
    {"status": "postponed"}, {"status": "suspended"}, {"status": "cancelled"},
])
def test_partial_score_is_not_a_completed_spread(state):
    row = dict(market_type="spreads", prediction="Point spread: Derry City +0.5", line_point=.5)
    assert grade_pick(row, dict(ireland(), **state)) == "pending"


def test_named_team_and_full_game_score_match_without_guessing_ambiguous_aliases():
    result = dict(home_team="Athletics", away_team="Los Angeles Dodgers", home_score=7, away_score=1)
    pick = dict(market_type="spreads", prediction="Point spread: Los Angeles Dodgers +1.5", line_point=1.5)
    assert grade_pick(pick, result) == "pending"
