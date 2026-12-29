from datetime import datetime, timezone, timedelta
import pytest
from autonomous_betting_agent.watch_feed import assemble
from autonomous_betting_agent.watch_reports import note, portable


@pytest.fixture
def sample():
    now = datetime(2026,12,28,18,tzinfo=timezone.utc)
    day = now.date()
    at = (now+timedelta(hours=2)).isoformat()
    game = dict(id=1, season=42, startTimeUTC=at, gameType=2, gameState="FUT",
                gameScheduleState="OK", venue={"default":"Rink"},
                awayTeam=dict(abbrev="TBL"), homeTeam=dict(abbrev="CAR"))
    rows = []
    for team,w in (("TBL",7),("CAR",4)):
        row = dict(date="2026-12-27",teamAbbrev={"default":team},teamName={"default":team},
                   goalDifferential=2,seasonId=42)
        for prefix in ("","road","home","l10"):
            for k,v in dict(GamesPlayed=10,Wins=w,Losses=10-w,OtLosses=0).items():
                row[prefix+k if prefix else k[0].lower()+k[1:]]=v
        rows.append(row)
    a,h = dict(abbreviation="TB"),dict(abbreviation="CAR")
    odds = dict(provider=dict(name="Sample"),awayTeamOdds=dict(team=a.copy()),
                homeTeamOdds=dict(team=h.copy()),overUnder=6,
                moneyline=dict(away=dict(close=dict(odds="+120")),home=dict(close=dict(odds="-130"))))
    c=dict(competitors=[dict(homeAway="home",team=h),dict(homeAway="away",team=a)],odds=[odds])
    event=dict(competitions=[c],date=at,status=dict(type=dict(state="pre")))
    return day, now, dict(gameWeek=[dict(date=str(day),games=[game])]),dict(standings=rows),dict(events=[event])


def test_read_only_report(sample):
    result=assemble(*sample)
    g,=result["games"]
    assert g["leader"]=="TBL" and note(g)=="Split / market CAR"
    assert not g["actionable"] and not g["odds_verified"]
    assert portable(result).startswith(b"%PDF")


@pytest.mark.parametrize("issue",["duplicate","time","side","missing","live"])
def test_drop_price_only(sample,issue):
    board=sample[-1]
    e=board["events"][0]
    if issue=="duplicate": board["events"].append(e)
    if issue=="time": e["date"]=sample[1].isoformat()
    if issue=="side": e["competitions"][0]["odds"][0]["awayTeamOdds"]["team"]["abbreviation"]="CAR"
    if issue=="missing": board.clear()
    if issue=="live": e["status"]["type"]["state"]="in"
    g,=assemble(*sample)["games"]
    assert g["market"] is None


@pytest.mark.parametrize("issue",["duplicate","started","neutral","stale","invalid"])
def test_drop_game(sample,issue):
    games=sample[2]["gameWeek"][0]["games"]
    row=sample[3]["standings"][0]
    if issue=="duplicate": games.append(games[0])
    if issue=="started": games[0]["startTimeUTC"]=sample[1].isoformat()
    if issue=="neutral": games[0]["neutralSite"]=True
    if issue=="stale": row["date"]="2026-12-26"
    if issue=="invalid": row["wins"]=15
    assert not assemble(*sample)["games"]
