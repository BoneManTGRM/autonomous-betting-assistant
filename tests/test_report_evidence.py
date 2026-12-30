from pathlib import Path
from copy import deepcopy
import pytest
from autonomous_betting_agent.prediction_report_archive import read_predictions,price
from autonomous_betting_agent.report_evidence import lookup, reference, archive, observe, code, decimal
from autonomous_betting_agent.frozen_prediction_magazine import render_magazine_predictions


def test_coverage_and_separation():
    games=read_predictions()
    assert len(games)==75
    assert sum(bool(price(g)) for g in games)==9
    assert sum(bool(lookup(g)["market"]) for g in games)==11
    assert all(lookup(g)["event"] and any(lookup(g)["players"].values()) for g in games)
    assert all(reference(g,lookup(g)) is None for g in games if not price(g))
    assert all(0<lookup(g)["estimate"]<1 for g in games)
    for m in archive()["models"].values():
        assert m["train"]>900 and m["validation"]>200
        assert m["brier"]<m["baseline"]
    g=games[0]
    assert reference(g,lookup(g))["ev"]>0>reference(g,lookup(g))["stressed"]
    assert lookup({**g, "leader":"BAD"}) is None


def test_matching_rejects_wrong_time_and_duplicate():
    g=read_predictions()[0]
    c={"competitors":[{"team":{"abbreviation":g[s]["code"],"id":str(j),"displayName":g[s]["name"]},"homeAway":s} for j,s in enumerate(["away","home"])]}
    event={"id":"123456","date":g["start"],"competitions":[c],"status":{"type":{"state":"pre"}}}
    t=g["observed"]
    def run(events,at=t):
        return observe(g,{"events":events},{},at,at)
    assert run([event])["event"]=="123456"
    assert run([event,event])["event"] is None
    assert run([event],g["start"])["event"] is None
    assert run([{**event,"date":t}])["event"] is None
    assert run([{**event,"status":{"type":{"state":"post"}}}])["event"] is None
    assert code("NBA","GS")=="GSW" and code("NHL","SJ")=="SJS"
    with pytest.raises(ValueError):
        decimal("NaN")


def test_refresh_does_not_promote_or_change_frozen_values():
    g=read_predictions()[0]
    before=deepcopy(g)
    e=lookup(g)
    for lang in ("en","es"):
        assert render_magazine_predictions([g],lang,observation=e).startswith(b"%PDF")
    assert g==before
    with pytest.raises(ValueError):
        render_magazine_predictions([g],observation={**e,"event":"BAD"})


def test_ui_refresh(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from autonomous_betting_agent import report_evidence
    monkeypatch.setattr(report_evidence,"refresh",lambda g:lookup(g))
    a=AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"),default_timeout=60).run().switch_page("pages/prediction_reports.py").run()
    for lang in ("English","Español"):
        a.radio(key="aba_radio_prediction_reports_language").set_value(lang).run()
        next(b for b in a.button if b.key and b.key.startswith("check_ABA-")).click().run()
        assert not a.exception and len(a.get("download_button"))>=1
        assert any("/app/static/prediction-magazines/"+("es/" if lang=="Español" else "")+"ABA-NHL-Magazine.pdf" in x.value for x in a.markdown)
