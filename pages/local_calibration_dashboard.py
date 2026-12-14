from __future__ import annotations

import streamlit as st

from autonomous_betting_agent.local_access import require_streamlit_access
from autonomous_betting_agent.local_calibration_view import render_calibration
from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.storage import LocalStorage

st.set_page_config(page_title="Local Calibration Dashboard", layout="wide")
LANG = render_app_sidebar("local_calibration_dashboard", language_key="local_calibration_dashboard_language")
require_streamlit_access(st, allow_roles={"admin"})

st.title("Panel de calibración local" if LANG == "es" else "Local Calibration Dashboard")
render_calibration(LocalStorage().load_rows(), LANG)
