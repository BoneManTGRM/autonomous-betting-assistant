"""One-recipient print files and deferred export checks."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import subscriber_export_center as exports
from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_ledger as ledger
from autonomous_betting_agent import subscriber_report


def _ledger(amount=12):
    return ledger.build_subscriber_ledger_reports("alpha", [
        dict(subscriber_id="s1", ledger_id="private-entry", date="2026-01-01", event_id="old",
             event="Private ledger event", result="pending", stake=amount),
    ])


def _preview(snapshot=None):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    profiles = [
        dict(subscriber_id="s1", name='Ángela <img src=x> & "Co."', bankroll=500, partner="Private partner",
             sportsbooks="Book"),
        dict(subscriber_id="s2", name="Other person", bankroll=750, sportsbooks="Different"),
    ]
    row = dict(
        event_id="e1", event="North & East vs South", sport="soccer", sportsbook="Book",
        market_type="total", selection="Over", line=2.5, decimal_odds=2.1,
        model_probability=.62, sports_analysis_supported=True, source_mode="manual_verified",
        verification_method="manual", manual_attestation=True,
        price_timestamp=now.isoformat(), event_start_utc=(now + timedelta(minutes=8)).isoformat(),
    )
    return signals.build_subscriber_intelligence("alpha", profiles, market_rows=[row], ledger_report=snapshot)


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        assert not any(key.startswith("on") or key in ("src", "href") for key, _ in attrs)


@pytest.mark.parametrize("lang,labels,empty", [
    ("en", ("Expected value", "Expires", "No automatic wagering or guaranteed returns."), "NO BET"),
    ("es", ("Valor esperado", "Vence", "No hay apuestas automáticas ni ganancias garantizadas."), "SIN APUESTA"),
])
def test_printable_report_is_offline_and_includes_only_current_recipient(lang, labels, empty):
    snapshot = _ledger()
    preview = _preview(snapshot)
    result = exports.build_subscriber_export_center("alpha", preview, snapshot, current_ledger=snapshot)
    assert "subscriber_report_html" in result["allowed_export_types"]
    html = exports.export_subscriber_html(result, "s1", lang)
    tags = Tags()
    tags.feed(html)
    assert not set(tags.tags).intersection({"script", "img", "iframe", "a", "link", "form", "object"})
    assert "default-src 'none'" in html and "@media print" in html and "width=device-width" in html
    assert all(s in html for s in (*labels, "Book", "Over · 2.5", "2.1", "62.0%", "47.6%", "+30.2%"))
    assert escape(preview["profiles"][0]["name"]) in html and "North &amp; East vs South" in html
    assert not any(s in html for s in ("Private partner", "Other person", "private-entry", "Private ledger event"))
    # A short event window truncates the usual 15 minute validity.
    row = preview["personalized_rows"][0]
    assert row["event_start_utc"] == row["expires_at_utc"]
    assert html.count(row["event_start_utc"]) == 2 and row["price_timestamp"] in html
    other = exports.export_subscriber_html(result, "s2", lang)
    assert empty in other and "Other person" in other and all(s not in other for s in ("Ángela", "North", "Book"))
    with pytest.raises(ValueError):
        exports.export_subscriber_html(result, "missing", lang)


def test_recipient_package_cannot_be_relabelled_or_edited_after_build():
    report = exports.build_subscriber_export_center("alpha", _preview())
    package = exports.subscriber_package(report, "s1")
    package["subscriber_name"] = "Other person"
    with pytest.raises(ValueError, match="changed"):
        exports.export_subscriber_html(report, "s1")


def test_stored_package_rechecks_exact_expiry_for_print_and_text(monkeypatch):
    report = exports.build_subscriber_export_center("alpha", _preview())
    row = exports.subscriber_package(report, "s1")["client_safe_rows"][0]
    assert "Book" in exports.export_subscriber_html(report, "s1")

    class AtExpiry(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(row["expires_at_utc"]).astimezone(tz)

    monkeypatch.setattr(subscriber_report, "datetime", AtExpiry)
    for render in (exports.export_subscriber_html, exports.export_subscriber_text):
        output = render(report, "s1")
        assert "NO BET" in output and "Book" not in output


def test_deferred_click_checks_session_changes_even_when_history_hidden(monkeypatch):
    downloads = {}
    button = st.download_button

    def capture(label, data, *args, **kwargs):
        downloads[label] = data
        return button(label, data, *args, **kwargs)

    monkeypatch.setattr(st, "download_button", capture)
    snapshot = _ledger()
    preview = _preview(snapshot)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"), default_timeout=30)
    app.session_state["aba_subscriber_workspace"] = "alpha"
    app.session_state["aba_subscriber_ledgers"] = {"alpha": snapshot}
    app.session_state["subscriber_intelligence_report"] = preview
    app.run().switch_page("pages/subscriber_export_center.py").run()
    app.checkbox(key="subscriber_export_include_ledger").uncheck().run()
    app.button(key="subscriber_export_run").click().run()
    assert not app.exception and not app.error and "Ledger · CSV" not in downloads
    assert "Book" in downloads["Printable report · HTML"]()
    assert "Private ledger event" not in downloads["All packages · JSON"]()

    app.session_state["aba_subscriber_ledgers"]["alpha"] = _ledger(20)
    for label in ("Printable report · HTML", "Download report · TXT", "Selections · CSV", "All packages · JSON"):
        with pytest.raises(ValueError, match="Sources changed"):
            downloads[label]()
    app.run()
    assert not app.exception and not app.get("download_button")
    app.button(key="subscriber_export_run").click().run()
    assert not app.exception and app.error and not app.get("download_button")
