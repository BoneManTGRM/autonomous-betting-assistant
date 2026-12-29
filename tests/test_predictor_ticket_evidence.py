"""Synthetic, offline checks of the Pro Predictor ticket boundary."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import json

import pytest
from streamlit.testing.v1 import AppTest
from autonomous_betting_agent.predictor_tickets import match_evidence, shortlist

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def pool():
    return [dict(event_id=str(i), event_start_utc="2099-06-01T18:00:00Z",
                 home_team=f"Home {i}", away_team=f"Away {i}", bookmaker="Synthetic",
                 sport_key="baseball_mlb", market_type="spreads", prediction=f"Home {i}",
                 line_point=1.5, decimal_price=1.25, market_probability=p)
            for i, p in enumerate([.91, .96, .83])]


def proof(ticket):
    identity = {k: ticket[k] for k in ("ticket_id", "book", "legs")}
    identity.update(currency="USD", stake=1, rules="fixture")
    lock = dict(identity, lock_id="L", locked="2099-06-01T17:29:00Z", model="fixture",
                direct=.87, offset=.85, lower=.81)
    quotes = [dict(ticket=identity, kind="book_combined_quote", provider=p, decimal=1.55,
                   receipt_id=p+t, active=True, at=t, observed=t)
              for p in ("a", "b") for t in ("2099-06-01T17:30:00Z", "2099-06-01T17:35:00Z")]
    return dict(lock=lock, quotes=quotes, origins={"a":"one", "b":"two"},
                receipts={"L":lock, **{q["receipt_id"]:q for q in quotes}})


def test_order_and_exclusions():
    rows = pool()
    before = deepcopy(rows)
    tickets = shortlist(rows + rows, now=NOW)
    assert rows == before and len(tickets) == 3
    assert tickets[0]["market_floor"] == pytest.approx(.87)
    assert tickets[0]["market_product"] == pytest.approx(.91*.96)
    for change in (dict(sport_key="soccer"), dict(home_team="away 0"), dict(event_id="0"),
                   dict(bookmaker="Other"), dict(market_probability=float("nan")),
                   dict(event_start_utc="2020-01-01T00:00:00Z")):
        assert not shortlist([rows[0],dict(rows[1], **change)], now=NOW)


def test_bound_lock_and_requote():
    ticket = shortlist(pool(), now=NOW)[0]
    data = proof(ticket)
    r = match_evidence(ticket, data)
    assert r["eligible"] and not r["actionable"] and r["status"] == "HOLD"
    assert r["roi"] == pytest.approx(.81*1.44-1.005)
    with pytest.raises(ValueError):
        match_evidence(shortlist(pool(), now=NOW)[1], data)
    data["quotes"][1]["at"] = "2099-06-01T17:34:59Z"
    with pytest.raises(ValueError):
        match_evidence(ticket, data)


def test_predictor_evidence_controls(monkeypatch):
    monkeypatch.delenv("ABA_PRIVATE_STUDY_DIR", raising=False)
    root = Path(__file__).resolve().parents[1]
    app = AppTest.from_file(str(root / "streamlit_app.py"), default_timeout=45).run()
    app.session_state["pro_predictor_latest_rows"] = pool()
    app.switch_page("pages/pro_predictor_volume.py").run()
    ticket = shortlist(pool(), now=NOW)[0]
    key = "pp_match_" + ticket["ticket_id"]

    def upload(widget, obj):
        app.file_uploader(key=widget).set_value(("fixture.json", json.dumps(obj).encode(),
                                                  "application/json")).run()
        assert not app.exception

    upload(key, proof(ticket))
    assert any("Structural check only" in c.value for c in app.caption)
    upload(key, {})
    assert app.error and not any("Structural check only" in c.value for c in app.caption)
    steps = [dict(game=i, confirmed=True, won=True, initial=1.25, price=1.25,
                  decision=f"2099-06-0{i}T17:00:00Z", filled=f"2099-06-0{i}T17:05:00Z",
                  start=f"2099-06-0{i}T18:00:00Z", settled=f"2099-06-0{i}T22:00:00Z")
             for i in [1,2]]
    upload("tl_chain_file", steps)
    assert any(m.label == "Unverified chain ROI" and m.value == "42.80%" for m in app.metric)
    upload("tl_chain_file", steps[::-1])
    assert not any(m.label == "Unverified chain ROI" for m in app.metric)
