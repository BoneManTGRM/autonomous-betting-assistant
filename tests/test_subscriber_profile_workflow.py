"""Local profiles and a real offline optimizer → profiles → export handoff."""
import csv
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import subscriber_intelligence as sub
from autonomous_betting_agent import market_optimizer_preview as optimizer


def profile(**changes):
    return dict({
        "subscriber_id": "ada", "name": "Ada, M.", "sportsbooks": "Caliente;Playdoit",
        "preferred_sports": "tennis, baseball", "preferred_bet_types": "moneyline;total",
        "risk_level": "conservative", "bankroll": 2000, "max_daily_bets": 3,
        "max_stake_per_bet": 10, "avoid_list": "Excluded;Other",
    }, **changes)


def offer(**changes):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    return dict({
        "event_id": "E1", "event": "A vs B", "sport": "tennis", "sportsbook": "Caliente",
        "market_type": "moneyline", "selection": "A", "decimal_odds": 2.1,
        "model_probability": 0.62, "model_probability_source": "sports model",
        "sports_analysis_supported": True, "event_start_utc": (now + timedelta(days=1)).isoformat(),
        "price_timestamp": (now - timedelta(minutes=1)).isoformat(), "source_mode": "manual_verified",
        "verification_method": "manual", "manual_attestation": True,
    }, **changes)


def test_export_restore_round_trip_preserves_profile_constraints_and_disabled_ids():
    profiles = [sub.normalize_profile(profile(subscriber_id=f"s{index}", enabled=index != 0)) for index in range(21)]
    exported = sub.export_profiles_csv({"profiles": profiles})
    assert sub.import_profiles("\ufeff" + exported) == profiles
    report = sub.build_subscriber_intelligence_from_text("alpha", exported, "", sub.csv_from_rows([offer()]))
    assert report["enabled_subscriber_count"] == len(report["subscriber_reports"]) == 20
    assert all(r["subscriber_id"] != "s0" and r["bet_count"] == 1 for r in report["subscriber_reports"])


@pytest.mark.parametrize("change", [
    {"subscriber_id": ""}, {"subscriber_id": "=cmd"}, {"name": "+unsafe"}, {"risk_level": "typo"},
    {"bankroll": "NaN"}, {"bankroll": 0}, {"sportsbooks": ""}, {"max_stake_per_bet": "Infinity"},
    {"max_daily_bets": -1}, {"max_daily_bets": "1.5"}, {"enabled": "maybe"}, {"profit_goal": "one"},
])
def test_invalid_profile_blocks_batch_without_partial_recommendations(change):
    profiles = [profile(subscriber_id="known"), profile(**change)]
    report = sub.build_subscriber_intelligence("alpha", profiles, market_rows=[offer()])
    assert report["subscriber_status"] == sub.BLOCKED and not report["personalized_rows"]
    # Hand-written CSV can contain text the app would neutralize on output.
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=profiles[1].keys())
    writer.writeheader()
    writer.writerows(profiles)
    with pytest.raises(ValueError):
        sub.import_profiles(buffer.getvalue())


@pytest.mark.parametrize("text", [
    "subscriber_id,enabled,Enabled\nx,true,false", 'subscriber_id,enabled\n"x,true',
    "subscriber_id,enabled\nx,true,extra", "subscriber_id,enabled\nx",
    "subscriber_id,sportsbooks,bankroll\na,book,1\nA,book,1",
])
def test_ambiguous_csv_is_rejected_atomically(text):
    with pytest.raises(ValueError):
        sub.import_profiles(text)


@pytest.mark.parametrize("params", [{"max_daily_bets": 0}, {"max_stake_per_bet": 0}, {"enabled": False}])
def test_zero_and_disabled_never_revert_to_actionable_defaults(params):
    report = sub.build_subscriber_intelligence("alpha", [profile(**params)], market_rows=[offer()])
    assert report["admin_summary"]["total_bet_recommendations"] == 0
    assert not any(row["recommended_stake"] for row in report["personalized_rows"])


def test_input_workspace_checksum_and_ambiguous_source():
    report = optimizer.build_market_optimizer_preview("alpha", [offer()])
    for workspace, source, rows in [
        ("beta", report, []), ("alpha", {**report, "optimizer_hash": "changed"}, []),
        ("alpha", report, [offer()]), ("alpha", None, [offer(workspace_id="beta")]),
        ("alpha", {"market_hunter_rows": "bad"}, []),
        ("alpha", None, [offer(workspace_id="alpha", test_window_id="beta")]),
    ]:
        result = sub.build_subscriber_intelligence(workspace, [profile()], source, rows)
        assert result["subscriber_status"] == sub.BLOCKED
        assert result["subscriber_reports"] == []


def app():
    root = Path(__file__).resolve().parents[1]
    return AppTest.from_file(str(root / "streamlit_app.py"), default_timeout=40).run()


def test_local_editor_disable_export_and_workspace_isolation():
    at = app().switch_page("pages/subscriber_intelligence.py").run()
    prefix = "sub_test_01_0_"
    for key, value in [("id", "ada"), ("name", "Ada"), ("sportsbooks", "Caliente")]:
        at.text_input(key=prefix + key).set_value(value)
    at.number_input(key=prefix + "bank").set_value(1000.0)
    at.number_input(key=prefix + "cap").set_value(10.0)
    at.button[0].click().run()
    assert not at.exception
    saved = at.session_state["aba_subscriber_profiles"]["test_01"]
    assert saved[0]["name"] == "Ada"
    at.radio(key="sub_mode_test_01").set_value("csv").run()
    at.text_area(key="subscriber_intelligence_market_csv_test_01").set_value(sub.csv_from_rows([offer()])).run()
    at.button(key="subscriber_intelligence_run").click().run()
    assert not at.exception
    assert at.session_state["subscriber_intelligence_report"]["subscriber_reports"][0]["bet_count"] == 1
    at.session_state["subscriber_export_center_report"] = {"old": True}
    at.selectbox(key="sub_select_test_01").select("ada").run()
    at.checkbox(key="sub_test_01_" + saved[0]["profile_hash"] + "_enabled").uncheck()
    at.button[0].click().run()
    assert not at.exception
    assert not at.session_state["aba_subscriber_profiles"]["test_01"][0]["enabled"]
    assert "subscriber_intelligence_report" not in at.session_state
    assert "subscriber_export_center_report" not in at.session_state
    at.text_input(key="subscriber_intelligence_workspace_id").set_value("beta").run()
    assert not at.exception and not at.dataframe
    assert at.selectbox(key="sub_select_beta").value == ""
    assert all("Caliente" not in str(widget.value) for widget in at.text_area)
    at.text_input(key="subscriber_intelligence_workspace_id").set_value("test_01").run()
    assert not at.exception
    assert not at.session_state["aba_subscriber_profiles"]["test_01"][0]["enabled"]


@pytest.mark.parametrize("spanish", [False, True])
def test_end_to_end_optimizer_profiles_and_recipient_downloads(spanish):
    at = app()
    if spanish:
        at.radio(key="aba_radio_global_language").set_value("Español").run()
    at.switch_page("pages/market_optimizer.py").run()
    at.text_input(key="market_optimizer_workspace_id").set_value("alpha").run()
    at.text_area(key="market_optimizer_market_csv").set_value(sub.csv_from_rows([offer()]))
    at.button(key="market_optimizer_run").click().run()
    assert not at.exception
    at.switch_page("pages/subscriber_intelligence.py").run()
    assert not at.exception and at.text_input(key="subscriber_intelligence_workspace_id").value == "alpha"
    at.text_area(key="subscriber_intelligence_profiles_csv_alpha").set_value(
        sub.csv_from_rows([profile(), profile(subscriber_id="private", name="Another person", sportsbooks="Playdoit")])
    )
    at.button(key="sub_import").click().run()
    assert not at.exception and not at.error
    at.button(key="subscriber_intelligence_run").click().run()
    assert not at.exception and not at.error
    result = at.session_state["subscriber_intelligence_report"]
    assert [item["bet_count"] for item in result["subscriber_reports"]] == [1, 0]
    at.switch_page("pages/subscriber_export_center.py").run()
    at.button(key="subscriber_export_run").click().run()
    assert not at.exception and not at.error
    assert len(at.get("download_button")) >= 2
    assert at.text and "Caliente" in at.text[0].value and "Another person" not in at.text[0].value
    assert ("vista previa" if spanish else "preview") in at.text[0].value.lower()


def test_exported_profile_csv_bound_to_its_workspace():
    data = sub.export_profiles_csv({"profiles": [sub.normalize_profile(profile())], "workspace_id": "alpha"})
    assert sub.import_profiles(data, "alpha") == [sub.normalize_profile(profile())]
    with pytest.raises(ValueError):
        sub.import_profiles(data, "beta")
    assert sub.build_subscriber_intelligence_from_text(
        "beta", data, "", sub.csv_from_rows([offer()])
    )["subscriber_status"] == sub.BLOCKED


@pytest.mark.parametrize("route", ["subscriber_intelligence", "subscriber_export_center", "subscriber_ledger"])
def test_configured_access_requires_admin_before_subscriber_tools(monkeypatch, route):
    monkeypatch.setenv("ABA_REQUIRE_LOGIN", "true")
    monkeypatch.setenv("ABA_ADMIN_CODE", "offline-fixture")
    at = app()
    at.session_state["aba_local_access_session"] = {"name": "client", "role": "client", "active": True}
    at.switch_page(f"pages/{route}.py").run()
    assert not at.exception and not at.get("download_button") and not at.title
    at.text_input(key="aba_local_access_name").set_value("admin")
    at.text_input(key="aba_local_access_code").set_value("offline-fixture")
    at.button(key="aba_local_access_enter").click().run()
    assert not at.exception and at.title
    at.button(key="aba_local_logout").click().run()
    assert not at.exception and not at.title
