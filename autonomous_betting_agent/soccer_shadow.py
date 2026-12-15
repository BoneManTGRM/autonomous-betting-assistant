"""Fixed, league-specific 1X2 research baseline. No storage, fitting or promotion.

Archived game dates cannot establish when results or prices became available.
The historical replay therefore remains separate from prospective evidence.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date as Date, datetime
import math
import re
import unicodedata
from typing import Any, Iterable, Mapping, NamedTuple

from .scorelines import estimate_scorelines
from .value_math import no_vig_probabilities

VERSION = "soccer-poisson-shadow-v1"
WINDOW, EMBARGO, PRIOR_GAMES, MIN_HISTORY = 365, 7, 10, 50
MAX_GOALS = 20
Row = Mapping[str, Any]


class _Game(NamedTuple):
    day: Date
    home: str
    away: str
    hg: int
    ag: int


def _text(value) -> str:
    text = unicodedata.normalize("NFC", " ".join(str(value).split()))
    return "" if text.casefold() in {"none", "nan", "null", "<na>", "n/a"} else text


def _fixture(league, day, home, away):
    return {"league": league, "date": day.isoformat() if day else None,
            "home_team": home, "away_team": away}


def _outcome(home: int, away: int) -> str:
    return "H" if home > away else "A" if away > home else "D"


def _score(row: Row) -> tuple[int, int]:
    goals = []
    for field in ("FTHG", "FTAG"):
        value = _text(row.get(field))
        if not re.fullmatch(r"[0-9]+(?:\.0+)?", value) or not math.isfinite(float(value)):
            raise ValueError("invalid_goals")
        goals.append(int(value.split(".")[0]))
    h, a = goals
    if _text(row.get("FTR")).upper() != _outcome(h, a):
        raise ValueError("inconsistent_result")
    return h, a


def _prices(row: Row) -> tuple[float, ...] | None:
    raw = [_text(row.get("B365" + side)) for side in "HDA"]
    if not all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", price) for price in raw):
        return None
    prices = tuple(map(float, raw))
    return prices if all(1 < v < math.inf for v in prices) else None


def _prepare(rows, league, *, before=None):
    """Collapse copies once. Conflicting scores cannot enter any later window."""
    if not _text(league):
        raise ValueError("missing_league")
    groups = defaultdict(list)
    excluded, games = [], []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("expected_football_data_rows")
        div, home, away = (_text(row.get(k)) for k in ("Div", "HomeTeam", "AwayTeam"))
        try:
            day = datetime.strptime(_text(row.get("Date")), "%d/%m/%Y").date()
        except ValueError:
            day = None
        info = _fixture(div, day, home, away)
        if before and (not day or day >= before):
            raise ValueError("history_requires_valid_prior_dates")
        if not day:
            excluded.append(dict(info, reason="invalid_date"))
        elif div != league:
            excluded.append(dict(info, reason="wrong_league"))
        elif not home or not away or home.casefold() == away.casefold():
            excluded.append(dict(info, reason="invalid_teams"))
        else:
            key = day, *sorted((home.casefold(), away.casefold()))
            groups[key].append((home, away, row))

    # Within one division an apparent second opponent on a match day is
    # ambiguous. Exclude both appearances instead of using input order.
    opponents = defaultdict(set)
    for day, a, b in groups:
        opponents[day, a].add(b)
        opponents[day, b].add(a)
    for (day, a, b), group in sorted(groups.items()):
        home, away, _ = min(group, key=lambda entry: entry[:2])
        info = _fixture(league, day, home, away)
        try:
            if len(opponents[day, a]) != 1 or len(opponents[day, b]) != 1:
                raise ValueError("conflicting_fixture")
            scores = {(h.casefold(), a.casefold(), *_score(r)) for h, a, r in group}
            if len(scores) != 1:
                raise ValueError("conflicting_fixture")
        except ValueError as exc:
            reason = "conflicting_fixture" if len(group) > 1 else str(exc)
            excluded.extend(dict(info, reason=reason) for _ in group)
            continue
        excluded.extend(dict(info, reason="duplicate_fixture") for _ in group[1:])
        _, _, hg, ag = scores.pop()
        games.append((_Game(day, home.casefold(), away.casefold(), hg, ag), info, [r for _, _, r in group]))
    return games, excluded


def _forecast(history, target, info):
    prior = [g for g in history if EMBARGO <= (target - g.day).days <= WINDOW]
    if len(prior) < MIN_HISTORY:
        raise ValueError("insufficient_history")
    hosts = [g for g in prior if g.home == info["home_team"].casefold()]
    visitors = [g for g in prior if g.away == info["away_team"].casefold()]

    def expected(field):
        mean = sum(getattr(g, field) for g in prior) / len(prior)
        if not mean:
            raise ValueError("zero_league_mean")

        def shrunk(games):
            return (sum(getattr(g, field) for g in games) + PRIOR_GAMES * mean) / (len(games) + PRIOR_GAMES)

        # Home goals measure both home attack and visitor concessions.
        # Away goals reverse those roles. Preserve the scoreline engine's floor.
        return max(.05, shrunk(hosts) * shrunk(visitors) / mean)

    home_xg, away_xg = expected("hg"), expected("ag")
    if max(home_xg, away_xg) > MAX_GOALS:
        raise ValueError("incomplete_score_grid")
    grid = estimate_scorelines(home_xg, away_xg, max_goals=MAX_GOALS, top_n=(MAX_GOALS + 1) ** 2)
    mass = math.fsum(p.probability for p in grid)
    if len(grid) != (MAX_GOALS + 1) ** 2 or not math.isclose(mass, 1, rel_tol=1e-7):
        raise ValueError("incomplete_score_grid")
    model = dict.fromkeys("HDA", 0.0)
    for pick in grid:
        model[_outcome(pick.home_score, pick.away_score)] += pick.probability / mass
    return dict(info, version=VERSION, research_only=True, promotion_allowed=False, model=model,
                home_xg=home_xg, away_xg=away_xg, history_games=len(prior),
                latest_history_date=prior[-1].day.isoformat())


def forecast_fixture(rows: Iterable[Row], *, league: str, date: str, home_team: str, away_team: str) -> dict:
    """Score an explicit ISO-dated fixture using prior results only, without prices."""
    target = Date.fromisoformat(str(date))
    home, away = _text(home_team), _text(away_team)
    if not home or not away or home.casefold() == away.casefold():
        raise ValueError("invalid_teams")
    games, _ = _prepare(rows, league, before=target)
    return _forecast((g for g, _, _ in games), target, _fixture(league, target, home, away))


def evaluate_soccer_shadow(rows: Iterable[Row], *, league: str, start: Date | str,
                           end: Date | str | None = None) -> dict:
    """Replay inclusive ISO dates. Only paired forecasts enter comparison.

    Exclusions include rejected input rows as well as unscored evaluation games.
    Missing prices have no bearing on subsequent score features.
    """
    start, end = Date.fromisoformat(str(start)), Date.fromisoformat(str(end)) if end is not None else Date.max
    if end < start:
        raise ValueError("invalid_evaluation_window")
    games, excluded = _prepare(rows, league)
    forecasts, history = [], []
    for game, info, copies in games:
        if game.day > end:
            break
        if game.day >= start:
            try:
                forecast = _forecast(history, game.day, info)
                prices = {_prices(row) for row in copies}
                if len(prices) != 1 or None in prices:
                    raise ValueError("invalid_or_conflicting_odds")
                odds = prices.pop()
                forecasts.append(dict(forecast, actual=_outcome(game.hg, game.ag),
                                      odds=dict(zip("HDA", odds)), market=dict(zip("HDA", no_vig_probabilities(odds)))))
            except ValueError as exc:
                excluded.append(dict(info, reason=str(exc)))
        history.append(game)
    excluded.sort(key=lambda r: (r["date"] or "", r["league"], r["home_team"], r["away_team"], r["reason"]))
    return {"version": VERSION, "research_only": True, "promotion_allowed": False,
            "forecasts": forecasts, "exclusions": excluded}
