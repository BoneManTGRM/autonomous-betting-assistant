"""Read-only public NHL watch feed. No ledger, lock, key or stake access."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

NY = ZoneInfo("America/New_York")
MX = ZoneInfo("America/Mexico_City")
NHL = "https://api-web.nhle.com/v1/"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard?dates="
ALIASES = {"TB": "TBL", "SJ": "SJS", "NJ": "NJD", "LA": "LAK", "WSH": "WSH", "MON": "MTL"}


def stamp(value):
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("Missing timezone")
    return d.astimezone(timezone.utc)


def team(row, split):
    def record(prefix):
        def val(k):
            return row[prefix+k] if prefix else row[k[0].lower()+k[1:]]
        n, w, l, ot = (val(k) for k in ("GamesPlayed", "Wins", "Losses", "OtLosses"))
        if not (n > 0 and n == w+l+ot and min(w,l,ot) >= 0):
            raise ValueError("Incomplete record")
        return f"{w}-{l}-{ot}", (2*w+ot)/(2*n)
    season, rate = record("")
    recent, form = record("l10")
    venue, local = record(split)
    return dict(code=row["teamAbbrev"]["default"], name=row["teamName"]["default"],
                season=season, recent=recent, venue=venue, gd=row["goalDifferential"],
                rate=rate, form=form, local=local, last=row["l10GamesPlayed"],
                index=.50*rate+.30*local+.20*form)


def match(event):
    (c,) = event["competitions"]
    sides = {x["homeAway"]: x["team"]["abbreviation"].upper() for x in c["competitors"]}
    if len(c["competitors"]) != 2 or event["status"]["type"]["state"] != "pre":
        raise ValueError("Not pregame")
    return tuple(ALIASES.get(sides[k], sides[k]) for k in ("away", "home")) + (stamp(event["date"]),)


def lines(event):
    try:
        (offer,) = event["competitions"][0]["odds"]
        for side, expected in zip(("away","home"), match(event)[:2]):
            code = offer[side+"TeamOdds"]["team"]["abbreviation"]
            if ALIASES.get(code, code) != expected:
                return None
        ml = offer["moneyline"]
        pair = [ml[side]["close"]["odds"] for side in ("away", "home")]
        if not all(re.fullmatch(r"[+-][0-9]{3,5}", v) and abs(int(v)) >= 100 for v in pair):
            return None
        def implied(x):
            return 100/(100+x) if x > 0 else -x/(100-x)
        a, h = map(implied, map(int, pair))
        return dict(book=offer["provider"]["name"], away=pair[0], home=pair[1],
                    away_share=a/(a+h), total=offer.get("overUnder"))
    except (KeyError, ValueError, IndexError, TypeError):
        return None


def assemble(day, now, schedule, standings, board):
    cutoff = now.astimezone(NY).date()-timedelta(days=1)
    if day < cutoff+timedelta(days=1) or now.tzinfo is None:
        raise ValueError("Future schedule required")
    games = [g for d in schedule["gameWeek"] if d["date"] == str(day) for g in d["games"]]
    ids = Counter(g["id"] for g in games)
    teams = {}
    for row in standings["standings"]:
        if row["date"] != str(cutoff):
            continue
        code = row["teamAbbrev"]["default"]
        teams[code] = row if code not in teams else None
    checks = {}
    for e in board.get("events") or []:
        try:
            key = match(e)
            checks[key] = e if key not in checks else None
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    reports = []
    for g in games:
        try:
            at = stamp(g["startTimeUTC"])
            if (ids[g["id"]] != 1 or g["gameScheduleState"] != "OK" or g["gameState"] not in ("FUT","PRE")
                    or at <= now or at.astimezone(NY).date() != day or g.get("neutralSite")
                    or g["gameType"] not in (2,3)):
                continue
            a, h = g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]
            if a == h or any(teams[k]["seasonId"] != g["season"] for k in (a,h)):
                continue
            away, home = team(teams[a],"road"), team(teams[h],"home")
            event = checks.get((a,h,at))
            price = lines(event) if event else None
            gap = away["index"]-home["index"]
            reports.append(dict(id=g["id"], path=g.get("gameCenterLink"), start=at.isoformat(), mexico=at.astimezone(MX).strftime("%Y-%m-%d %H:%M"),
                                venue=g["venue"]["default"], away=away, home=home, gap=gap,
                                leader=a if gap>0 else h if gap<0 else "—",
                                matched=bool(event), market=price, cutoff=str(cutoff),
                                status="WATCH", research_only=True, actionable=False, odds_verified=False))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return dict(day=str(day), observed=now.isoformat(), excluded=len(games)-len(reports),
                games=sorted(reports,key=lambda r:(-abs(r["gap"]),r["start"],r["id"])))


def fetch(day):
    now = datetime.now(timezone.utc)
    cutoff = now.astimezone(NY).date()-timedelta(days=1)
    with requests.Session() as s:
        s.mount("https://", HTTPAdapter(max_retries=Retry(total=1, backoff_factor=.4,
                status_forcelist=(502,503,504), allowed_methods={"GET"}, respect_retry_after_header=False)))
        def read(url):
            r = s.get(url, timeout=(4,10))
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict):
                raise ValueError("Unexpected feed")
            return data
        schedule = read(NHL+"schedule/"+str(day))
        standings = read(NHL+"standings/"+str(cutoff))
        try:
            board = read(ESPN+day.strftime("%Y%m%d"))
        except (requests.RequestException, ValueError):
            board = {}
    return assemble(day, datetime.now(timezone.utc), schedule, standings, board)

