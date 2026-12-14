from __future__ import annotations

from autonomous_betting_agent.local_access import check_local_access, open_session


def test_open_session_defaults_to_active_no_login(monkeypatch):
    monkeypatch.delenv("ABA_REQUIRE_LOGIN", raising=False)
    session = open_session()
    assert session.active is True
    assert session.role == "admin"


def test_check_local_access_accepts_secret_backed_admin():
    session = check_local_access(
        "admin",
        "local-code",
        {
            "ABA_ADMIN_NAME": "admin",
            "ABA_ADMIN_CODE": "local-code",
        },
    )
    assert session.active is True
    assert session.role == "admin"


def test_check_local_access_rejects_wrong_code():
    session = check_local_access(
        "admin",
        "bad-code",
        {
            "ABA_ADMIN_NAME": "admin",
            "ABA_ADMIN_CODE": "local-code",
        },
    )
    assert session.active is False


def test_first_render_honors_streamlit_login_requirement(monkeypatch):
    from autonomous_betting_agent.local_access import local_access_required

    monkeypatch.delenv("ABA_REQUIRE_LOGIN", raising=False)
    assert local_access_required({"ABA_REQUIRE_LOGIN": True})
    assert local_access_required({"ABA_REQUIRE_LOGIN": " yes "})
    assert not local_access_required({"ABA_REQUIRE_LOGIN": "false"})
    monkeypatch.setenv("ABA_REQUIRE_LOGIN", "true")
    assert local_access_required({"ABA_REQUIRE_LOGIN": False})


def test_streamlit_secrets_gate_protected_pages_before_environment_population(monkeypatch):
    import pytest
    from types import SimpleNamespace
    from unittest.mock import Mock
    from autonomous_betting_agent.local_access import authenticated_admin, require_streamlit_access

    monkeypatch.delenv("ABA_REQUIRE_LOGIN", raising=False)
    st = SimpleNamespace(secrets={"ABA_REQUIRE_LOGIN": "true"}, session_state={}, info=Mock(),
                         text_input=Mock(return_value=""), button=Mock(return_value=False),
                         stop=Mock(side_effect=RuntimeError("login required")))
    with pytest.raises(RuntimeError, match="login required"):
        require_streamlit_access(st, allow_roles={"admin"})
    assert not authenticated_admin(st)
    st.session_state["aba_local_access_session"] = {"active": True, "role": "admin"}
    assert authenticated_admin(st)
