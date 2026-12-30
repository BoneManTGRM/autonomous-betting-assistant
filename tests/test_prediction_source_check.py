from copy import deepcopy
from autonomous_betting_agent.prediction_report_archive import read_predictions
from autonomous_betting_agent.prediction_source_check import recheck_selected_game

def test_nhl_current_identity_is_not_quote_verification():
    g = next(g for g in read_predictions() if g["league"] == "NHL")
    orig = deepcopy(g)
    payload = {"id": int(g["id"]), "awayTeam":{"abbrev":g["away"]["code"]},
               "homeTeam":{"abbrev":g["home"]["code"]}, "startTimeUTC":g["start"], "gameState":"FUT"}
    r = recheck_selected_game(g, lambda u: payload)
    assert r["status"] == "MATCHED" and r["identity_matched"]
    assert not r["price_verified"] and not r["execution_verified"] and g == orig
    payload["awayTeam"]["abbrev"] = "BAD"
    assert recheck_selected_game(g, lambda u: payload)["status"] == "IDENTITY_MISMATCH"

def test_nba_identity_injury_evidence_and_changed_schedule():
    g = next(g for g in read_predictions() if g["league"] == "NBA")
    p = {"header":{"id":g["id"],"competitions":[{"date":g["start"],"competitors":[
        {"homeAway":side,"team":{"abbreviation":g[side]["code"]}} for side in ("away","home")
    ]}]},"injuries":[{"team":{"abbreviation":g["away"]["code"]},"injuries":[
        {"athlete":{"displayName":"Example Player"},"status":"Out","date":"2026-12-30"}
    ]},{"team":{"abbreviation":"BAD"},"injuries":[{"athlete":{"displayName":"Wrong team"},"status":"Out"}]}]}
    r = recheck_selected_game(g, lambda u:p)
    assert r["status"]=="MATCHED" and len(r["injuries"])==1 and not r["price_verified"]
    p["header"]["competitions"][0]["date"]="2026-12-31T21:00:00Z"
    assert recheck_selected_game(g, lambda u:p)["status"]=="SCHEDULE_CHANGED_OR_UNKNOWN"
    assert recheck_selected_game(g, lambda u:None)["status"]=="UNAVAILABLE"
