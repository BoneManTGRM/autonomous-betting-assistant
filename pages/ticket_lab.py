"""Standalone entry point for the shared research controls."""
import streamlit as st

from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.ticket_panel import render_ticket_panel

st.set_page_config(page_title="ABA · Ticket Lab", layout="wide")
lang = render_app_sidebar("ticket_lab", language_key="ticket_lab_language")


render_ticket_panel(lang)
