import json
import re
from collections import Counter
from pathlib import Path

import pytest
from autonomous_betting_agent.prediction_report_archive import (
    FILE, read_predictions, render_predictions, price, selected_team,
)


def test_frozen_predictions_and_pdf():
    rows=read_predictions()
    assert Counter(g["league"] for g in rows)=={"NHL":36,"NBA":39}
    assert sum(price(g) is not None for g in rows)==9
    assert len({(g["league"],g["id"]) for g in rows})==75
    for g in rows:
        assert selected_team(g)["code"]==g["leader"]
    for league,n in (("NHL",36),("NBA",39)):
        data=render_predictions(tuple(g for g in rows if g["league"]==league))
        assert data.startswith(b"%PDF")
        assert len(re.findall(rb"/Type /Page\b",data))==n
    assert render_predictions((rows[0],),"es").startswith(b"%PDF")


@pytest.mark.parametrize("change",["duplicate","postgame","winner","invalid_price","bad_gap"])
def test_reject_changed_archive(tmp_path,change):
    a=json.loads(Path(FILE).read_text())
    g=a["games"][0]
    if change=="duplicate": a["games"].append(g)
    elif change=="postgame": g["observed"]=g["start"]
    elif change=="winner":g["leader"]=g["home"]["code"] if g["leader"]==g["away"]["code"] else g["away"]["code"]
    elif change=="invalid_price":g["market"]["away"]="0"
    elif change=="bad_gap":g["gap"]+=0.1
    p=tmp_path/"bad.json";p.write_text(json.dumps(a))
    with pytest.raises(ValueError):read_predictions(p)


def test_prediction_reports_page_all_leagues(monkeypatch):
    from streamlit.testing.v1 import AppTest
    app=AppTest.from_file(str(Path(__file__).resolve().parent.parent/"streamlit_app.py"),default_timeout=60).run().switch_page("pages/prediction_reports.py").run()
    assert not app.exception
    assert app.metric[0].label=="Predicted winner"
    assert "Seattle" in app.metric[0].value
    app.radio(key="prediction_reports_league").set_value("NBA").run()
    assert not app.exception
    assert "Boston" in app.metric[0].value
    app.radio(key="prediction_reports_league").set_value("MLB").run()
    assert not app.exception
    assert any("offseason" in w.value for w in app.warning)
    assert not app.metric
