import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import ticket_research as lab
from autonomous_betting_agent.odds_api import is_research_projection, odds_api_payload_to_rows
from autonomous_betting_agent.sidebar_nav import ADVANCED_NAV_KEY, GLOBAL_LANGUAGE_KEY

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in ("ABA_PRIVATE_STUDY_DIR", "ABA_PRIVATE_REPLAY_ARCHIVE"):
        monkeypatch.delenv(key, raising=False)


def example():
    v = dict(graded=2, wins=1, win_rate=.5, roi=-.25)
    pair = dict(reference=v, challenger=v, dates=2, delta_interval=[0., 0.], worst_drop_one_date=0.)
    return dict(schema="aba_research_765", research_only=True, actionable=False, status="HOLD",
                evidence="historical_individual_price_products", verified_unseen=0, verified_roi=None,
                verified_win_rate=None, models={k:v for k in lab.MODELS}, paired={k:pair for k in lab.MODELS[1:]})


@pytest.mark.parametrize("language", ["English", "Español"])
def test_home_to_lab(language):
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=60)
    app.session_state[GLOBAL_LANGUAGE_KEY] = language
    app.run()
    app.checkbox(key=ADVANCED_NAV_KEY).check().run()
    assert any("ticket_lab" in p.proto.page for p in app.sidebar.get("page_link"))
    app.switch_page("pages/ticket_lab.py").run()
    assert not app.exception
    assert app.title[0].value == ("Ticket Lab" if language == "English" else "Laboratorio de boletos")
    assert app.metric[0].value == "10.22%"
    app.number_input(key="tl_delay").set_value(299).run()
    assert app.warning and not app.success
    app.selectbox(key="tl_n").select(4).run()
    app.selectbox(key="tl_loss_4").select(1).run()
    assert app.metric[2].value == "-100.50%"
    assert not app.exception


def test_replay_upload():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=60).run().switch_page("pages/ticket_lab.py").run()
    app.file_uploader[0].set_value(("study.json",json.dumps(example()).encode(),"application/json")).run()
    assert not app.error and not app.exception
    app.selectbox(key="tl_model").select("strict").run()
    app.file_uploader[0].set_value(("bad.json",b"{}", "application/json")).run()
    assert app.error and not app.exception
    assert not any(x.key == "tl_model" for x in app.selectbox)


def test_hold_and_limits():
    result = lab.scenario(.80,1.4965625,1.4765625,300)
    assert result["meets"] and is_research_projection(result)
    assert odds_api_payload_to_rows([result]) == []
    assert not lab.scenario(.79,2,2,300)["meets"]
    assert not lab.scenario(.9,2,1.97,300)["meets"]
    assert len(lab.rollover([1.3]*4,2)) == 2
    assert lab.rollover([1.3]*2,0)[-1][-1] == pytest.approx(1.235**2)
    with pytest.raises(ValueError):
        lab.rollover([1.0,1.2],0)


@pytest.mark.parametrize("change", ["production","nan","sizes","bounds","missing"])
def test_fail_closed(change):
    d=example()
    if change=="production":
        d["actionable"]=True
    elif change=="nan":
        d["models"]["762"]["roi"]=float("nan")
    elif change=="sizes":
        d["paired"]["market"]["dates"]=3
    elif change=="bounds":
        d["paired"]["market"]["delta_interval"]=[1,-1]
    else:
        d["models"].pop("strict")
    with pytest.raises((ValueError,KeyError)):
        lab.read_summary(json.dumps(d).encode())


def test_workspace_candidate_review():
    key = "pro_predictor_latest_rows"
    state = dict(aba_test_window_id="alpha")
    state[key] = [
        dict(event="A vs B", test_window_id="alpha"),
        dict(event="C vs D", test_window_id="beta"),
        dict(event="E vs F", test_window_id="alpha", research_only=True)]
    assert [r["event"] for r in lab.current_candidates(state,key)] == ["A vs B"]


def test_native_review():
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=60).run()
    app.session_state["pro_predictor_latest_rows"] = [
        dict(event=f"Home{i} vs Away{i}", event_id=f"fixture{i}", selection=f"Home{i}",
             market_type="moneyline", decimal_odds=2.0, model_probability=.6,
             sport="baseball", sportsbook="demo") for i in range(2)]
    app.switch_page("pages/ticket_lab.py").run()
    app.multiselect[0].set_value([0,1]).run()
    assert not app.exception
    assert any("Exposure" in x.value for x in app.markdown)
