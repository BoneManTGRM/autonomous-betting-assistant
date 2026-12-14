import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import subscriber_export_center as export_center
from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_ledger as ledger


def _intelligence_report():
    profiles = [
        dict(subscriber_id="s1", name="Sub One", enabled=True, partner="Marco", plan="starter",
             risk_level="conservative", bankroll=1000, sportsbooks="caliente"),
        dict(subscriber_id="s2", name="Sub Two", enabled=True, partner="direct", plan="pro",
             risk_level="aggressive", bankroll=750, sportsbooks="playdoit"),
    ]
    now = datetime.now(timezone.utc).replace(microsecond=0)
    row = dict(
        event="A vs B", event_id="e1", sport="tennis", sportsbook="caliente", market_type="moneyline",
        selection="A", decimal_odds=2.1, model_probability=.66, risk_level="LOW",
        price_timestamp=now.isoformat(), event_start_utc=(now + timedelta(hours=1)).isoformat(),
        source_mode="manual_verified", verification_method="manual", manual_attestation=True,
        sports_analysis_supported=True, final_action="PLAYABLE VALUE",
    )
    return signals.build_subscriber_intelligence("test_01", profiles, market_rows=[row])


def _ledger_report():
    return ledger.build_subscriber_ledger_reports("test_01", [
        dict(subscriber_id="s1", ledger_id="l1", event_id="e1", stake=100, odds=2.1, result="win"),
        dict(subscriber_id="s1", ledger_id="l2", event_id="e1", stake=50, odds=2.1, result="loss"),
        dict(subscriber_id="s2", ledger_id="l3", event_id="e2", stake=50, odds=2.1, result="loss"),
    ])


def test_build_export_package_pairs_report_and_ledger():
    profile = _intelligence_report()["profiles"][0]
    report = _intelligence_report()["subscriber_reports"][0]
    candidate = report["recommendations"][0]
    candidate["private_debug"] = "must stay out"
    candidate.pop("recommendation_id")
    candidate["recommendation_id"] = signals.stable_hash("subrec", candidate, 18)
    ledger_summary = _ledger_report()["subscriber_summaries"][0]
    ledger_rows = [row for row in _ledger_report()["ledger_rows"] if row["subscriber_id"] == "s1"]
    package = export_center.build_export_package(profile, report, ledger_summary, ledger_rows)

    assert package["subscriber_id"] == "s1"
    assert package["package_status"] == "READY"
    assert package["has_report"] is True
    assert package["has_ledger"] is True
    assert package["recommendation_count"] == 1
    assert package["ledger_row_count"] == 2
    assert package["client_safe_rows"]
    assert "private_debug" not in json.dumps(package["client_safe_rows"])


def test_build_export_packages_includes_all_source_subscribers():
    packages = export_center.build_export_packages(
        _intelligence_report()["profiles"],
        _intelligence_report()["subscriber_reports"],
        _ledger_report()["subscriber_summaries"],
        _ledger_report()["ledger_rows"],
    )

    assert len(packages) == 2
    assert {package["subscriber_id"] for package in packages} == {"s1", "s2"}


def test_partner_summary_and_distribution_rows():
    packages = export_center.build_export_packages(
        _intelligence_report()["profiles"],
        _intelligence_report()["subscriber_reports"],
        _ledger_report()["subscriber_summaries"],
        _ledger_report()["ledger_rows"],
    )
    partners = export_center.partner_summary(packages)
    plans = export_center.distribution_rows(packages, "plan")
    risks = export_center.distribution_rows(packages, "risk_level")

    assert any(row["partner"] == "Marco" and row["subscriber_count"] == 1 for row in partners)
    assert any(row["plan"] == "starter" for row in plans)
    assert any(row["risk_level"] == "aggressive" for row in risks)


def test_build_subscriber_export_center_exports():
    report = export_center.build_subscriber_export_center("test_01", _intelligence_report(), _ledger_report())
    payload = json.loads(export_center.export_subscriber_export_center_json(report))

    assert payload["schema_version"] == "subscriber_export_center_v1"
    assert payload["export_status"] == "EXPORT CENTER READY"
    assert payload["package_count"] == 2
    assert payload["admin_dashboard_summary"]["subscriber_count"] == 2
    assert payload["admin_dashboard_summary"]["total_bet_count"] == 1
    assert payload["admin_dashboard_summary"]["total_profit_loss"] == 10
    assert payload["preview_only"] is True
    assert payload["files_written"] == 0
    assert payload["live_changes"] == 0
    assert "package_id" in export_center.export_package_index_csv(report)
    assert "partner" in export_center.export_partner_summary_csv(report)
    assert "plan" in export_center.export_plan_distribution_csv(report)
    assert "risk_level" in export_center.export_risk_distribution_csv(report)
    assert "personal_action" in export_center.export_client_safe_rows_csv(report)
    assert "subscriber_count" in export_center.export_admin_dashboard_json(report)
    assert "check_id" in export_center.export_export_checks_csv(report)
    assert "export_hash" in export_center.export_export_manifest_json(report)


def test_build_subscriber_export_center_warns_missing_ledger():
    ledger_report = ledger.select_subscriber_ledger(_ledger_report(), "s1")
    report = export_center.build_subscriber_export_center("test_01", _intelligence_report(), ledger_report)

    assert report["export_status"] == "REVIEW REQUIRED"
    assert any(row["check_id"] == "missing_ledgers" and row["status"] == "WARN" for row in report["export_checks"])


def test_build_subscriber_export_center_from_text():
    report = export_center.build_subscriber_export_center_from_text("test_01", json.dumps(_intelligence_report()), json.dumps(_ledger_report()), "")

    assert report["package_count"] == 2
    assert report["export_status"] == "EXPORT CENTER READY"


def test_build_subscriber_export_center_blocks_missing_sources():
    report = export_center.build_subscriber_export_center("test_01", {}, {})

    assert report["export_status"] == "BLOCKED"
    assert any(row["status"] == "FAIL" for row in report["export_checks"])


def test_subscriber_export_center_has_no_external_client_paths():
    source = open("autonomous_betting_agent/subscriber_export_center.py", encoding="utf-8").read()
    for token in ("requests" + ".", "httpx" + ".", "urllib" + "."):
        assert token not in source


def test_invalid_sources_produce_no_downloadable_records():
    i, l = _intelligence_report(), _ledger_report()
    blocked = [
        export_center.build_subscriber_export_center("wrong", i, l),
        export_center.build_subscriber_export_center("test_01", i, dict(l, workspace_id="wrong")),
        export_center.build_subscriber_export_center("test_01", dict(i, preview_only=False), l),
        export_center.build_subscriber_export_center("test_01", i, dict(l, ledger_status="BLOCKED")),
        export_center.build_subscriber_export_center("test_01", i, dict(l, ledger_hash="edited")),
        export_center.build_subscriber_export_center("test_01", i, l, [{"name": "s1"}]),
        export_center.build_subscriber_export_center("test_01", i, l, current_profiles=[]),
        export_center.build_subscriber_export_center_from_text("test_01", json.dumps(i), "bad json"),
        export_center.build_subscriber_export_center_from_text("test_01", json.dumps(i), "", "subscriber_id\n"),
        export_center.build_subscriber_export_center_from_text("test_01", json.dumps(i), "", "subscriber_id,subscriber_id\ns1,s2"),
    ]
    for result in blocked:
        assert result["export_status"] == "BLOCKED"
        assert not result["export_packages"]
        assert not export_center.export_client_safe_rows_csv(result)
        assert "Sub One" not in export_center.export_subscriber_export_center_json(result)


def test_only_matching_active_profiles_receive_reports_or_history():
    i, l = _intelligence_report(), _ledger_report()
    saved = [i["profiles"][0], dict(i["profiles"][1], enabled=False)]
    report = export_center.build_subscriber_export_center(
        "test_01", i, l, [{"subscriber_id": "s1"}, {"subscriber_id": "s2", "enabled": True}],
        current_profiles=saved,
    )
    assert report["package_count"] == 1
    assert report["admin_dashboard_summary"]["total_profit_loss"] == 60
    assert "Sub Two" not in json.dumps(report)
    with pytest.raises(ValueError):
        export_center.subscriber_package(report, "s2")

    saved[0]["bankroll"] = 200
    report = export_center.build_subscriber_export_center("test_01", _intelligence_report(), l, current_profiles=saved)
    assert report["export_status"] == "BLOCKED"


@pytest.mark.parametrize("wrong_id", ["s2", "unknown_subscriber", "", None])
def test_rejects_mixed_or_unassigned_nested_recipients(wrong_id):
    i, l = _intelligence_report(), _ledger_report()
    r = i["subscriber_reports"][0]
    r["recommendations"][0]["subscriber_id"] = wrong_id
    with pytest.raises(ValueError):
        export_center.build_export_package(i["profiles"][0], r, l["subscriber_summaries"][0], l["ledger_rows"][:2])


def test_rechecks_expired_quotes_before_export_and_does_not_trust_counters():
    i, l = _intelligence_report(), _ledger_report()
    r = i["subscriber_reports"][0]
    assert r["bet_count"] == 1
    r["recommendations"][0]["price_timestamp"] = "2020-01-01T00:00:00Z"
    r["recommendations"][0]["why"] = {"s2": "private"}
    package = export_center.build_export_package(i["profiles"][0], r, l["subscriber_summaries"][0], l["ledger_rows"][:2])
    assert package["bet_count"] == 0 and package["no_bet_count"] == 1
    assert package["rejected_count"] == 1 and package["client_safe_rows"][0]["recommended_stake"] == 0
    assert "private" not in json.dumps(package)


def test_bilingual_one_person_report_works_without_ledger():
    report = export_center.build_subscriber_export_center("test_01", _intelligence_report())
    assert report["export_status"] == "REVIEW REQUIRED"
    assert report["admin_dashboard_summary"]["portfolio_roi"] is None
    for lang, pos, neg in (("en", "Expected value", "NO BET"), ("es", "Valor esperado", "SIN APUESTA")):
        text = export_center.export_subscriber_text(report, "s1", lang)
        assert all(v in text for v in (pos, "caliente", "2.1", "Sub One", "A vs B"))
        assert "Sub Two" not in text and "Marco" not in text
        other = export_center.export_subscriber_text(report, "s2", lang)
        assert neg in other and "Sub One" not in other and "caliente" not in other


def test_repeated_render_in_session_expires_after_workspace_or_source_change():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"), default_timeout=30)
    app.session_state["subscriber_intelligence_report"] = _intelligence_report()
    app.session_state["subscriber_ledger_report"] = _ledger_report()
    app.run().switch_page("pages/subscriber_export_center.py").run()
    assert not app.exception
    app.button(key="subscriber_export_run").click().run()
    assert not app.exception
    assert "Sub One" in app.text[0].value and "Sub Two" not in app.text[0].value
    app.selectbox[0].set_value("s2").run()
    app.radio(key="aba_radio_subscriber_export_center_language").set_value("Español").run()
    assert "SIN APUESTA" in app.text[0].value and "Sub One" not in app.text[0].value

    app.text_area(key="subscriber_export_profiles_csv").set_value("subscriber_id\ns1").run()
    assert not app.exception and not app.text and not app.get("download_button")
    app.button(key="subscriber_export_run").click().run()
    assert "Sub One" in app.text[0].value
    app.text_input(key="subscriber_export_workspace_id").set_value("different").run()
    assert not app.exception and not app.text and not app.get("download_button")
    assert "subscriber_export_center_report" not in app.session_state
    assert not app.text_area(key="subscriber_export_profiles_csv").value


def test_download_revalidates_after_idle_tab(monkeypatch):
    import streamlit as st
    from autonomous_betting_agent import market_optimizer_preview

    real_download = st.download_button
    generated = {}

    def capture(label, data, *args, **kwargs):
        generated[label] = data
        return real_download(label, data, *args, **kwargs)

    monkeypatch.setattr(st, "download_button", capture)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"), default_timeout=30)
    app.session_state["subscriber_intelligence_report"] = _intelligence_report()
    app.run().switch_page("pages/subscriber_export_center.py").run()
    app.button(key="subscriber_export_run").click().run()
    assert not app.exception
    report = generated["Download report · TXT"]
    assert "Expected value" in report()

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(minutes=16)

    monkeypatch.setattr(market_optimizer_preview, "datetime", Later)
    assert "NO BET" in report()
    assert "NO BET" in generated["Selections · CSV"]()
    assert json.loads(generated["All packages · JSON"]())["admin_dashboard_summary"]["total_bet_count"] == 0


def test_shared_event_and_incomplete_results_do_not_inflate_admin_metrics():
    rows = [
        dict(subscriber_id="s1", event_id="shared", result="win", stake=100, odds=1.5),
        dict(subscriber_id="s2", event_id="shared", result="loss", odds=1.8),
    ]
    result = export_center.build_subscriber_export_center(
        "test_01", _intelligence_report(), ledger.build_subscriber_ledger_reports("test_01", rows)
    )
    summary = result["admin_dashboard_summary"]
    assert summary["total_unique_events"] == 1 and summary["total_ledger_rows"] == 2
    assert summary["portfolio_roi"] is None and summary["total_profit_loss"] is None
    assert "includes_estimates_before_unspecified_fees" in summary["roi_bases"]
