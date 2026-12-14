"""Admin-only final results for existing proof records through both dashboards."""
from pathlib import Path
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import storage
from autonomous_betting_agent.odds_lock_tools import proof_hash, proof_id_from_hash

ROOT = Path(__file__).resolve().parents[1]


def _lock(event, **fields):
    row = dict(
        event=event, sport="soccer", prediction="B", market_type="moneyline",
        event_start_utc="2025-01-02T00:00:00Z", locked_at_utc="2025-01-01T00:00:00Z",
        bookmaker="Fixture Book", decimal_price=2, model_probability=.7,
        agent_decision="play_small", result_status="pending",
    )
    row.update(fields)
    row["proof_hash"] = proof_hash(row)
    row["proof_id"] = proof_id_from_hash(row["proof_hash"])
    return row


@pytest.fixture
def store(tmp_path, monkeypatch):
    database = storage.LocalStorage(tmp_path / "test.sqlite", tmp_path / "csv")
    monkeypatch.setattr(storage, "LocalStorage", lambda: database)
    database.save_row(_lock("A at B"), ledger_type="official")
    database.save_row(_lock("Research event"), ledger_type="research")
    database.save_row(_lock("Upcoming event", event_start_utc="2099-01-01T00:00:00Z"), ledger_type="official")
    return database


def _app(monkeypatch, page="local_calibration_dashboard", *, role="admin", spanish=False):
    monkeypatch.setenv("ABA_REQUIRE_LOGIN", "true" if role else "false")
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=30)
    if role:
        app.session_state["aba_local_access_session"] = {"name": "test", "role": role, "active": True}
    app.run().switch_page(f"pages/{page}.py").run()
    assert not app.exception
    if spanish:
        app.radio(key=f"aba_radio_{page}_language").set_value("Español").run()
    return app


def _select(app, name="A at B"):
    proof = _lock(name)["proof_id"]
    app.selectbox(key="aba_pending_forecast_all").set_value(proof).run()
    assert not app.exception
    return f"aba_settlement_{proof}"


def _submit(app):
    next(b for b in app.button if b.label in {"Save final result", "Guardar resultado final"}).click().run()
    assert not app.exception


@pytest.mark.parametrize("page,spanish", [("local_control_center", False), ("local_calibration_dashboard", True)])
def test_evidence_is_required_and_the_selected_proof_is_refreshed_in_place(monkeypatch, store, page, spanish):
    app = _app(monkeypatch, page, spanish=spanish)
    pending = app.selectbox(key="aba_pending_forecast_all")
    assert len(pending.options) == 1 and "A at B" in pending.options[0]
    key = _select(app)
    identity = next(t.value for t in app.text if "A at B" in t.value)
    for token in ("soccer", "moneyline", "2025-01-02", "70.00%", _lock("A at B")["proof_id"]):
        assert token in identity
    assert app.selectbox(key=f"{key}_grade").value is None
    app.selectbox(key=f"{key}_grade").set_value("loss")
    app.text_input(key=f"{key}_source").set_value("League results")
    app.text_input(key=f"{key}_url").set_value("https://example.org/results/1")
    _submit(app)
    assert not any(row.get("graded_at_utc") for row in store.load_rows())
    app.checkbox(key=f"{key}_confirmed").check()
    app.text_input(key=f"{key}_url").set_value("https://example.org/results/1?token=private")
    _submit(app)
    assert not any(row.get("graded_at_utc") for row in store.load_rows())
    assert not any("private" in m.value for m in app.error)
    app.text_input(key=f"{key}_url").set_value("https://example.org/results/1")
    _submit(app)
    settled = [row for row in store.load_rows() if row.get("graded_at_utc")]
    assert len(settled) == 1 and settled[0]["proof_id"] == _lock("A at B")["proof_id"]
    assert settled[0]["independently_verified"] is False
    assert not any(w.key == "aba_pending_forecast_all" for w in app.selectbox)
    assert any(w.value == "0.4900" for w in app.metric)
    manual = "sin verificación independiente" if spanish else "without independent verification"
    assert any(manual + " · 1" in c.value for c in app.caption)
    assert any("resultado final" in s.value if spanish else "Final result saved" in s.value for s in app.success)


@pytest.mark.parametrize("role", [None, "client", "demo"])
def test_unauthenticated_or_non_admin_cannot_settle(monkeypatch, store, role):
    app = _app(monkeypatch, role=role)
    assert not any(w.key == "aba_pending_forecast_all" for w in app.selectbox)


def test_switching_records_does_not_carry_over_private_evidence_or_confirmations(monkeypatch, store):
    store.save_row(_lock("C at D"), ledger_type="official")
    app = _app(monkeypatch)
    first = _select(app)
    app.selectbox(key=f"{first}_grade").set_value("win")
    app.text_input(key=f"{first}_url").set_value("https://example.org/results/1")
    app.checkbox(key=f"{first}_confirmed").check()
    second = _select(app, "C at D")
    assert app.selectbox(key=f"{second}_grade").value is None
    assert app.text_input(key=f"{second}_url").value == ""
    assert not app.checkbox(key=f"{second}_confirmed").value
    assert not any(row.get("graded_at_utc") for row in store.load_rows())


def test_storage_error_does_not_leak_private_data(monkeypatch, store):
    from autonomous_betting_agent import local_calibration_view

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("private SQLite details")

    monkeypatch.setattr(local_calibration_view, "settle_forecast", broken)
    app = _app(monkeypatch)
    key = _select(app)
    app.selectbox(key=f"{key}_grade").set_value("push")
    app.checkbox(key=f"{key}_confirmed").check()
    _submit(app)
    assert app.error and "private SQLite details" not in app.error[0].value
    assert not any(row.get("graded_at_utc") for row in store.load_rows())


def test_stale_submission_cannot_change_the_next_pending_record(monkeypatch, store):
    from autonomous_betting_agent.forecast_settlement import settle_forecast

    store.save_row(_lock("C at D"), ledger_type="official")
    app = _app(monkeypatch)
    key = _select(app)
    app.selectbox(key=f"{key}_grade").set_value("win")
    app.text_input(key=f"{key}_source").set_value("League results")
    app.text_input(key=f"{key}_url").set_value("https://example.org/results/1")
    app.checkbox(key=f"{key}_confirmed").check()
    assert settle_forecast(store, _lock("A at B")["proof_id"], "loss",
                           source_name="League results", source_url="https://example.org/results/1", confirmed=True)
    _submit(app)
    assert [r["event"] for r in store.load_rows() if r.get("graded_at_utc")] == ["A at B"]
    assert not any(w.value for w in app.checkbox if str(w.key).endswith("_confirmed"))


def test_csv_fallback_is_read_only(monkeypatch, store):
    rows = store.load_rows()
    monkeypatch.setattr(store, "store", None)
    monkeypatch.setattr(store, "load_rows", lambda: rows)
    app = _app(monkeypatch)
    assert not any(w.key == "aba_pending_forecast_all" for w in app.selectbox)
    assert any("SQLite" in m.value for m in app.info)
