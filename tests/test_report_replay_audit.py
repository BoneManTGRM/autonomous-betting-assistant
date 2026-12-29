from pathlib import Path
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from autonomous_betting_agent.report_studio_service import build_report_studio_cards
from autonomous_betting_agent.report_replay_audit import replay_table
from autonomous_betting_agent.report_verification_gate import classify_report_row, AUDIT_ONLY


def sample():
    return dict(event_id="test", event="Away @ Home", prediction="Away +2.5",
                sport="MLB", market_type="spreads", line_point=2.5, sportsbook="Sample",
                odds_source="ABA historical archive", odds_verified=False,
                model_probability_source="market_baseline_only", model_probability=.74,
                price_timestamp="2026-08-01T10:00:00Z", event_start_utc="2026-08-01T10:35:00Z",
                decimal_price=1.31)


@pytest.mark.parametrize("p", [.74, .95])
def test_market_input_never_becomes_forecast(p):
    row = dict(sample(), model_probability=p)
    card = build_report_studio_cards([row], source_note="uploaded:games.csv")[-1].iloc[0]
    assert card.report_market_baseline == p
    assert card.report_break_even == pytest.approx(1/1.31)
    for k in ("model_probability", "expected_value_per_unit", "model_market_edge"):
        assert pd.isna(card[k])
    assert card.report_verification_class == classify_report_row(row)["report_verification_class"] == AUDIT_ONLY
    assert not card.odds_verified and not card.official_publish_ready


def test_independent_model_still_retains_negative_value():
    row = dict(sample(), model_probability_source="independent_simulation")
    card = build_report_studio_cards([row])[-1].iloc[0]
    assert card.expected_value_per_unit == pytest.approx(.74*1.31-1)
    assert not card.official_publish_ready


def replay():
    return pd.DataFrame([dict(start="2026-08-01 10:35:00", model="762", id=123, book="sample",
                              apk=1, bpk=2, aprob=.74, bprob=.76, apitch=.8, bpitch=None,
                              aprice=1.31, bprice=1.32, joint=.59, guard=.53, lower=.52)])


def test_outcomes_cannot_change_decision():
    df = replay()
    a = replay_table(df.assign(won=True, net=2))
    pd.testing.assert_frame_equal(a, replay_table(df.assign(won=False, net=-1)))
    assert a.iloc[0].status == "HOLD"
    assert a.iloc[0].required_delayed == pytest.approx(1+(1.105/.52-1)/.8)
    assert pd.isna(a.iloc[0].bpitch)
    with pytest.raises(ValueError):
        replay_table(pd.concat([df, df]))
    with pytest.raises(ValueError):
        replay_table(df.assign(joint=1.01))


def test_report_studio_replay_upload():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"streamlit_app.py"), default_timeout=45)
    app.run().switch_page("pages/report_studio.py").run()
    assert not app.exception
    app.file_uploader[0].set_value([("results764.csv", replay().to_csv(index=False).encode(), "text/csv")]).run()
    assert not app.exception and not app.error
    assert any("required_delayed" in d.value and d.value.iloc[0].status == "HOLD" for d in app.dataframe)
    assert not app.get("download_button")

