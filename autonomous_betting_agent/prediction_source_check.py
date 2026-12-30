"""Read-only public evidence recheck. Never rewrites the frozen forecast.

A later event lookup can confirm schedule identity, but never retroactively
verifies an archived price, injuries at capture, or a five-minute execution.
"""
from datetime import datetime, timezone
import re


def _utc(value):
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (TypeError, ValueError):
        return None


def public_endpoint(game):
    ident = str(game["id"])
    if not re.fullmatch(r"[0-9]{5,12}", ident):
        raise ValueError("Invalid game identifier")
    if game["league"] == "NHL":
        return f"https://api-web.nhle.com/v1/gamecenter/{ident}/landing"
    if game["league"] == "NBA":
        return f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={ident}"
    raise ValueError("Unsupported frozen league")


def _identity(game, payload):
    if game["league"] == "NHL":
        return (payload.get("id"), payload.get("awayTeam", {}).get("abbrev"),
                payload.get("homeTeam", {}).get("abbrev"), payload.get("startTimeUTC"),
                payload.get("gameState"))
    header = payload.get("header", {})
    competitions = header.get("competitions", [])
    if len(competitions) != 1:
        return (None,) * 5
    comp = competitions[0]
    sides = {v.get("homeAway"): v.get("team", {}).get("abbreviation")
             for v in comp.get("competitors", [])}
    from .report_evidence import code
    return (header.get("id") or comp.get("id"), code("NBA", sides.get("away")), code("NBA", sides.get("home")),
            comp.get("date"), comp.get("status", {}).get("type", {}).get("name"))


def recheck_selected_game(game, fetch=None):
    url = public_endpoint(game)
    now = datetime.now(timezone.utc).isoformat()
    result = {"source": url, "checked_at": now, "status": "UNAVAILABLE",
              "identity_matched": False, "injuries": [], "price_verified": False,
              "execution_verified": False, "current_price": None}
    try:
        if fetch is None:
            import requests
            response = requests.get(url, timeout=(5, 10), allow_redirects=False,
                                    headers={"Accept": "application/json"})
            if response.status_code != 200:
                result["http_status"] = response.status_code
                return result
            payload = response.json()
        else:
            payload = fetch(url)
        if not isinstance(payload, dict):
            return result
        ident, away, home, start, state = _identity(game, payload)
        if (str(ident) != str(game["id"]) or away != game["away"]["code"]
                or home != game["home"]["code"]):
            result["status"] = "IDENTITY_MISMATCH"
            return result
        result["identity_matched"] = True
        result["scheduled_utc"] = start
        result["game_state"] = state
        actual, original = _utc(start), _utc(game["start"])
        result["status"] = ("MATCHED" if actual is not None and actual == original
                            else "SCHEDULE_CHANGED_OR_UNKNOWN")
        # Only explicitly reported player statuses for the matched teams.
        # Empty/missing reports never mean the team is injury-free.
        if game["league"] == "NBA":
            from .report_evidence import code
            for group in payload.get("injuries") or []:
                if not isinstance(group, dict):
                    continue
                side = code("NBA", group.get("team", {}).get("abbreviation"))
                if side not in (away, home):
                    continue
                for injury in group.get("injuries") or []:
                    if not isinstance(injury, dict):
                        continue
                    player = str(injury.get("athlete", {}).get("displayName") or "").strip()
                    status = str(injury.get("status") or "").strip()
                    if player and status:
                        result["injuries"].append({"team": side, "player": player, "status": status,
                                                   "reported_date": str(injury.get("date") or "")})
        return result
    except Exception:
        # No response bodies, request secrets or untrusted exception strings
        # are propagated to the public report.
        return result
