"""The reset page must authorize the session before touching workspace storage."""
import builtins
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from autonomous_betting_agent import pick_hold_store


@pytest.fixture
def workspace(monkeypatch):
    monkeypatch.setenv("ABA_REQUIRE_LOGIN", "true")
    monkeypatch.setattr(builtins, "get_secret", lambda *names: "", raising=False)
    snapshot = Mock(return_value=pd.DataFrame({"rows": [1]}))
    clear = Mock(return_value=1)
    monkeypatch.setattr(pick_hold_store, "store_snapshot", snapshot)
    monkeypatch.setattr(pick_hold_store, "clear_all_held_rows", clear)
    monkeypatch.setattr(st.cache_data, "clear", Mock())
    monkeypatch.setattr(st.cache_resource, "clear", Mock())
    return snapshot, clear


def _page(role=None, active=True):
    root = Path(__file__).resolve().parents[1]
    app = AppTest.from_file(str(root / "streamlit_app.py"), default_timeout=30)
    if role:
        app.session_state["aba_local_access_session"] = {"name": "test", "role": role, "active": active}
    app.run().switch_page("pages/reset_storage.py").run()
    assert not app.exception
    return app


@pytest.mark.parametrize("role,active", [(None, False), ("demo", True), ("client", True), ("admin", False)])
def test_reset_rejects_unauthorized_sessions_before_storage(workspace, role, active):
    snapshot, clear = workspace
    app = _page(role, active)
    assert app.text_input(key="aba_local_access_name")
    assert "aba_test_window_id" not in app.session_state
    assert not app.main.checkbox and not app.dataframe
    assert [button.label for button in app.main.button] == ["Enter"]
    snapshot.assert_not_called()
    clear.assert_not_called()


@pytest.mark.parametrize("role", ["admin", None], ids=["signed-in-admin", "offline"])
def test_reset_still_requires_confirmation_for_authorized_sessions(workspace, role, monkeypatch):
    snapshot, clear = workspace
    if role is None:
        monkeypatch.delenv("ABA_REQUIRE_LOGIN")
    app = _page(role)
    snapshot.assert_called_once_with("test_01")
    assert app.main.button[0].disabled
    app.main.checkbox[0].check().run()
    assert not app.main.button[0].disabled
    clear.assert_not_called()
    app.main.button[0].click().run()
    assert not app.exception
    clear.assert_called_once_with("test_01")


def test_revoked_admin_cannot_apply_a_previously_confirmed_reset(workspace):
    snapshot, clear = workspace
    app = _page("admin")
    app.main.checkbox[0].check().run()
    snapshot.reset_mock()
    del app.session_state["aba_local_access_session"]
    app.main.button[0].click().run()
    assert not app.exception
    snapshot.assert_not_called()
    clear.assert_not_called()


def test_open_profile_cannot_reset_remote_storage(workspace, monkeypatch):
    snapshot, clear = workspace
    monkeypatch.delenv("ABA_REQUIRE_LOGIN")
    monkeypatch.setattr(pick_hold_store, "github_store_enabled", lambda: True)
    app = _page()
    assert "Sign in as an administrator" in app.warning[0].value
    assert not app.main.checkbox and not app.main.button
    snapshot.assert_not_called()
    clear.assert_not_called()


def test_authenticated_admin_can_review_remote_reset(workspace, monkeypatch):
    snapshot, clear = workspace
    monkeypatch.setattr(pick_hold_store, "github_store_enabled", lambda: True)
    app = _page("admin")
    snapshot.assert_called_once_with("test_01")
    assert app.main.button[0].disabled
    clear.assert_not_called()
