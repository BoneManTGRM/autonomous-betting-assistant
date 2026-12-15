"""Fixed probability screens share one aggregate-only display across both surfaces."""

from copy import deepcopy
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent.forecast_report import (
    accuracy_sections, render_accuracy_html, target_section, target_table_html,
)
from autonomous_betting_agent.hit_rate_audit import Pick, audit_picks
from autonomous_betting_agent.local_calibration_review import review_calibration
from tests.test_forecast_accuracy import lock, NOW


def sample():
    return audit_picks([
        Pick("A", "2025-02-01", .65, 1.75, "loss"),
        Pick("B", "2025-02-02", .70, 1.5, "win"),
        Pick("C", "2025-02-02", .80, 1.4, "loss"),
        Pick("D", "2025-02-03", .90, 1.2, "push"),
        Pick("E", "2025-02-04", .93, 1.1, "unresolved"),
        Pick("F", "2025-02-05", .92, 1.15, "void"),
    ], population=10)


def test_cutoffs_use_original_denominators_and_separate_returns_from_accuracy():
    report = {"target_audit": sample()}
    report["target_audit"]["rows"].reverse()
    original = deepcopy(report)
    section = target_section(report, "en")
    assert report == original
    assert section.headers == ("Metric", "All", "≥70%", "≥80%", "≥90%")
    values = {label: row for label, *row in section.rows}
    assert values["Coverage"] == ["60.0%", "50.0%", "40.0%", "30.0%"]
    assert values["Selected"] == ["6", "5", "4", "3"]
    assert values["Decided"] == ["3", "2", "1", "0"]
    assert values["Distinct dates"] == ["2", "1", "1", "0"]
    assert values["Hit rate"] == ["33.3%", "50.0%", "0.0%", "—"]
    assert values["Unit ROI"] == ["-37.50%", "-16.67%", "-50.00%", "0.00%"]
    assert values["Mean decimal odds"][-1] == "1.150"
    assert values["Wilson 95% low"][1] == "9.5%"
    assert values["Wilson 95% high"][1] == "90.5%"
    for key in ("Pushes", "Voids", "Pending or missing"):
        assert values[key][-1] == "1"
    for key in ("Wilson 95% low", "Wilson 95% high"):
        assert values[key][-1] == "—"
    assert "6 eligible out of 10" in section.note and "overlap" in section.note


def test_no_eligible_events_no_fabricated_estimates_and_no_private_fields():
    assert target_section({}, "en") is None
    report = review_calibration([lock(0, grade="pending")], now=NOW)
    report["target_audit"] = audit_picks([], population=0)
    section = target_section(report, "es-MX")
    values = {label: row for label, *row in section.rows}
    for key in ("Aciertos", "Cobertura", "ROI por unidad", "Momio decimal medio"):
        assert values[key] == ["—"] * 4
    assert accuracy_sections(report, "es") == []
    html = render_accuracy_html(report, "es-MX")
    assert 'lang="es-MX"' in html and target_table_html(section) in html
    assert "Aciertos por probabilidad mínima" in html and "sin verificar" in html
    assert "Private event" not in html and "Private Book" not in html
    assert "<script>" not in target_table_html(replace(section, rows=[("<script>", "a", "b", "c", "d")]))


@pytest.mark.parametrize("lang", ["en", "es"])
def test_tracker_and_html_use_the_same_table_and_preserve_base_sections(monkeypatch, lang):
    from autonomous_betting_agent import local_calibration_view as view

    report = review_calibration([lock(0)], now=NOW)
    report.pop("target_audit", None)
    before = accuracy_sections(report, lang)
    assert len(before) == 4
    assert "aba-target" not in render_accuracy_html(report, lang)
    report["target_audit"] = sample()
    assert accuracy_sections(report, lang) == before
    section = target_section(report, lang)
    table = target_table_html(section)
    assert table in render_accuracy_html(report, lang)
    monkeypatch.setattr(view, "review_calibration", lambda *a, **kw: report)
    app = AppTest.from_string(
        "from autonomous_betting_agent.local_calibration_view import render_calibration\n"
        f"render_calibration([{{}}], '{lang}')"
    ).run(timeout=15)
    assert not app.exception
    assert any(section.title in item.value for item in app.markdown)
    assert any(section.note == item.value for item in app.caption)
    assert any("≥90%" in item.proto.body and "-16.67%" in item.proto.body for item in app.get("html"))
