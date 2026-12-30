"""Rebuild the supplementary research file from public sources before games.
Run python -m tools.build_report_evidence CACHE_DIR. Store raw responses only
in a private local cache. Reuse each weekly schedule and team feed.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import sys
import numpy as np

from autonomous_betting_agent.prediction_report_archive import read_predictions, timestamp
from autonomous_betting_agent.report_evidence import BASE, SPORT, FILE, endpoints, fetch_public, observe, code


def cached(root, name, url):
    file=root/(name+".json")
    if not file.exists():
        data=fetch_public(url)
        file.write_text(json.dumps({"url":url,"at":datetime.now(timezone.utc).isoformat(),"source":data}))
    x=json.loads(file.read_text())
    if x["url"]!=url:
        raise ValueError("Unexpected source")
    return x


def fixtures(root,league,year):
    end=date(2026,4,20) if year==2025 else date(2026,12,28)
    seen={}
    if league=="NHL":
        d=date(year,10,1)
        while d<=end:
            obj=cached(root,"NHL-week-"+str(d),"https://api-web.nhle.com/v1/schedule/"+str(d))["source"]
            for day in obj["gameWeek"]:
                for e in day["games"]:
                    if day["date"]>str(end) or e["gameType"]!=2 or e["gameState"] not in ("FINAL","OFF"):
                        continue
                    a,h=e["awayTeam"],e["homeTeam"]
                    seen[e["id"]]=(day["date"],a["abbrev"],h["abbrev"],a["score"],h["score"],
                                   e["gameOutcome"]["lastPeriodType"] in ("OT","SO"),bool(e.get("neutralSite")))
            d+=timedelta(days=7)
    else:
        from zoneinfo import ZoneInfo
        for team in range(1,31):
            obj=cached(root,f"NBA-team-{year+1}-{team}",BASE+f"basketball/nba/teams/{team}/schedule?season={year+1}")["source"]
            for e in obj["events"]:
                c=e["competitions"][0]
                day=timestamp(e["date"]).astimezone(ZoneInfo("America/New_York")).date()
                if day>end or e["seasonType"]["type"]!=2 or c["status"]["type"]["name"]!="STATUS_FINAL":
                    continue
                sides={v["homeAway"]:v for v in c["competitors"]}
                a,h=sides["away"],sides["home"]
                row=(str(day),code(league,a["team"]["abbreviation"]),code(league,h["team"]["abbreviation"]),
                     int(a["score"]["value"]),int(h["score"]["value"]),False,bool(c.get("neutralSite")))
                if seen.setdefault(e["id"],row)!=row:
                    raise ValueError("Inconsistent NBA game")
    return sorted(seen.values())


def examples(rows):
    hist=defaultdict(list)
    out=[]
    def form(team, home):
        games=hist[team]
        split=[v for v,b in games if b==home]
        if len(games)<10 or len(split)<3:
            return None
        return .5*np.mean([v for v,b in games])+.3*np.mean(split)+.2*np.mean([v for v,b in games[-10:]])
    last={}
    for d,a,h,x,y,ot,neutral in sorted(rows):
        if x==y or last.get(a)==d or last.get(h)==d:
            raise ValueError("Invalid or duplicate team day")
        last[a]=last[h]=d
        f,g=form(a,False),form(h,True)
        if f is not None and g is not None and not neutral:
            out.append([1.,g-f,float(y>x)])
        hist[a].append((1 if x>y else .5 if ot else 0,False))
        hist[h].append((1 if y>x else .5 if ot else 0,True))
    return np.asarray(out)


def estimate(root,l):
    train,hold=[examples(fixtures(root,l,y)) for y in (2025,2026)]
    if len(train)<900 or len(hold)<200:
        raise ValueError("Insufficient history")
    X,y=train[:,:2],train[:,2]
    beta=np.zeros(2)
    penalty=np.diag([0.,1.])
    for _ in range(15):
        p=1/(1+np.exp(-X@beta))
        H=X.T@((p*(1-p))[:,None]*X)+penalty
        beta+=np.linalg.solve(H,X.T@(y-p)-penalty@beta)
    p=1/(1+np.exp(-hold[:,:2]@beta))
    y2=hold[:,2]
    return dict(train=len(y),validation=len(y2),beta=beta.tolist(),brier=float(np.mean((p-y2)**2)),
                baseline=float(np.mean((np.mean(y)-y2)**2)),home_rate=float(np.mean(y)),
                accuracy=float(np.mean((p>=.5)==y2)),mean_forecast=float(p.mean()),actual_home=float(y2.mean()))


def build(root):
    root.mkdir(exist_ok=True,parents=True)
    doc={"models":{l:estimate(root,l) for l in SPORT},"games":{}}
    print(doc["models"])
    for g in read_predictions():
        l=g["league"]
        board_url,inj_url=endpoints(g)
        board=cached(root,l+"-board-"+g["day"],board_url)
        inj=cached(root,l+"-injuries",inj_url)
        r=observe(g,board["source"],inj["source"],board["at"],inj["at"])
        if not r["event"]:
            raise ValueError("Frozen event mismatch or already started: "+g["id"])
        alpha,b=doc["models"][l]["beta"]
        ph=1/(1+np.exp(-alpha-b*(g["home"]["index"]-g["away"]["index"])))
        r.update(identity=[g["away"]["code"],g["home"]["code"],g["start"],g["leader"]],
                 estimate=float(ph if g["leader"]==g["home"]["code"] else 1-ph))
        doc["games"][l+":"+g["id"]]=r
    FILE.write_text(json.dumps(doc,ensure_ascii=False,separators=(",",":")),encoding="utf-8")


if __name__=="__main__":
    build(Path(sys.argv[1]))
