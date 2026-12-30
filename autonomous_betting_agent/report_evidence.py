"""Supplemental public observations. No grading, locking or account writes."""
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import re

from .prediction_report_archive import timestamp, MX, price

BASE = "https://site.api.espn.com/apis/site/v2/sports/"
SPORT = {"NBA":"basketball/nba", "NHL":"hockey/nhl"}
ALIASES = {"NBA":{"NO":"NOP", "NY":"NYK", "UTAH":"UTA", "GS":"GSW", "SA":"SAS", "WSH":"WAS", "PHO":"PHX", "BK":"BKN"},
           "NHL":{"LA":"LAK","SJ":"SJS","NJ":"NJD","TB":"TBL","WSH":"WSH","WAS":"WSH","MON":"MTL","UTAH":"UTA"}}
FILE = Path(__file__).resolve().parents[1]/"assets/prediction_reports/supplement.json"


def code(league, raw):
    return ALIASES[league].get(raw, raw)


def endpoints(game):
    root = BASE + SPORT[game["league"]] + "/"
    d = datetime.strptime(game["day"], "%Y-%m-%d")
    return root+"scoreboard?dates="+d.strftime("%Y%m%d"), root+"injuries"


def decimal(raw):
    if not re.fullmatch(r"[+-]?\d{3,5}",str(raw)) or abs(int(raw)) < 100:
        raise ValueError("Invalid American odds")
    n = int(raw)
    return 1+(n/100 if n>0 else -100/n)


def _team(league,item):
    return code(league,item["team"]["abbreviation"])


def match(game, board):
    matches = []
    for e in board.get("events", []):
        try:
            c, = e["competitions"]
            if len(c["competitors"]) != 2 or c.get("neutralSite"):
                continue
            sides = {v["homeAway"]:v for v in c["competitors"]}
            if any(_team(game["league"],sides[s]) != game[s]["code"] for s in ("away","home")):
                continue
            if game["league"] == "NBA" and str(e["id"]) != str(game["id"]):
                continue
            if timestamp(e["date"]) != timestamp(game["start"]) or e["status"]["type"]["state"]!="pre":
                continue
            if not str(e["id"]).isdigit():
                continue
            matches.append((str(e["id"]),c,sides))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return matches[0] if len(matches)==1 else None


def quote(game, competition):
    valid = []
    for o in competition.get("odds") or []:
        try:
            book = str(o["provider"]["name"]).strip()
            if not book or book=="None":
                continue
            pair = {"book":book}
            for s in ("away","home"):
                team = o[s+"TeamOdds"]
                if _team(game["league"],team)!=game[s]["code"]:
                    raise ValueError("Wrong team")
                raw = o["moneyline"][s]["close"]["odds"]
                decimal(raw)
                if team.get("moneyLine") is not None and float(team["moneyLine"])!=int(raw):
                    raise ValueError("Conflicting price")
                pair[s]=f"{int(raw):+d}"
            valid.append(pair)
        except (KeyError,ValueError,TypeError,AttributeError):
            continue
    return valid[0] if len(valid)==1 else None


def observe(game, board, injuries, at, injury_at):
    result={"at":at, "injury_at":injury_at, "event":None, "market":None, "players":{}}
    if not timestamp(game["observed"]) <= timestamp(at) < timestamp(game["start"]):
        return result
    event=match(game,board)
    if not event:
        return result
    ident,comp,sides=event
    result.update(event=ident,market=quote(game,comp))
    if not timestamp(game["observed"]) <= timestamp(injury_at) < timestamp(game["start"]):
        return result
    try:
        stamp=timestamp(injuries["timestamp"])
        if not -60 <= (timestamp(injury_at)-stamp).total_seconds() <= 86400:
            return result
    except (KeyError, ValueError, AttributeError, TypeError):
        return result
    result["feed_time"]=injuries["timestamp"]
    for s in ("away","home"):
        team=sides[s]["team"]
        groups=[x for x in injuries.get("injuries") or [] if isinstance(x,dict) and
                str(x.get("id",""))==str(team.get("id")) and x.get("displayName")==team.get("displayName")]
        if len(groups)!=1 or not team.get("id"):
            continue
        players={}
        for i in groups[0].get("injuries") or []:
            try:
                name=i["athlete"]["displayName"].strip()
                date=timestamp(i["date"])
                if not name or not i["status"] or date>timestamp(injury_at) or date>stamp:
                    continue
                if name not in players or date>timestamp(players[name][2]):
                    players[name]=[name,i["status"],i["date"]]
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        result["players"][s]=sorted(players.values(),key=lambda x:timestamp(x[2]),reverse=True)
    return result


def fetch_public(url):
    import requests
    response=requests.get(url,timeout=(4,9),allow_redirects=False,headers={"Accept":"application/json"})
    if response.status_code!=200:
        raise ValueError("Source unavailable")
    return response.json()


def refresh(game, fetch=fetch_public):
    if datetime.now(timezone.utc)>=timestamp(game["start"]):
        return None
    data=[]
    for url in endpoints(game):
        try:
            payload=fetch(url)
        except Exception:
            payload={}
        data.append((payload if isinstance(payload,dict) else {},datetime.now(timezone.utc).isoformat()))
    return observe(game,data[0][0],data[1][0],data[0][1],data[1][1])


@lru_cache(maxsize=1)
def archive():
    if not FILE.is_file():
        return {}
    return json.loads(FILE.read_text(encoding="utf-8"))


def lookup(game):
    item=archive().get("games",{}).get(game["league"]+":"+game["id"])
    if item and item["identity"]==[game["away"]["code"],game["home"]["code"],game["start"],game["leader"]]:
        return item
    return None


def reference(game, observation):
    p=price(game)
    if not p:
        return None
    d=decimal(p)
    prob=observation["estimate"]
    a,h=(1/decimal(game["market"][s]) for s in ("away","home"))
    return dict(implied=1/d, fair=(1/d)/(a+h), edge=prob-1/d, ev=prob*d-1,
                stressed=prob*(1+.8*(d-1))-1, required=1.1/(1+.8*(d-1)))


def mx(t):
    return timestamp(t).astimezone(MX).strftime("%d/%m %H:%M")


def status_label(status, es):
    if not es:
        return status
    return {"Out":"Baja", "Day-To-Day":"Día a día", "Questionable":"En duda",
            "Doubtful":"Poco probable", "Probable":"Probable", "Suspension":"Suspensión",
            "Injured Reserve":"Reserva por lesión"}.get(status, "Ver fuente")
