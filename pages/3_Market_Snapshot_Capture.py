from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

from autonomous_betting_agent.nba_price_paper_replay import capture_nba_receipts, compare
from autonomous_betting_agent.live_odds import list_sports, scan_market
from autonomous_betting_agent.market_snapshots import append_snapshot_csv, latest_snapshot_with_movement, summaries_to_snapshot_frame, top_market_movers

st.set_page_config(page_title="Market Snapshot Capture", layout="wide")
st.title("Market Snapshot Capture")
st.caption("One-button line-movement capture using The Odds API only.")

with st.expander("NBA moneyline paper replay"):
    st.caption("Research only. No bets, new odds requests, or changes to live picks.")
    st.caption("Upload a JSON array of recorded picks, paired entry and close receipts, and actual settlements. "
               "Choose the holdout dates before viewing results.")
    replay_upload = st.file_uploader("Paper replay file", type=["json"], key="aba_nba_replay_file")
    replay_cutoff = st.text_input("Holdout start (ISO 8601 with timezone)", key="aba_nba_replay_cutoff")
    replay_as_of = st.text_input("Settlement cutoff (ISO 8601 with timezone)", key="aba_nba_replay_asof")
    if st.button("Run paper replay", key="aba_nba_replay_run"):
        try:
            if replay_upload is None or replay_upload.size > 8 * 1024 * 1024:
                raise ValueError("Require a JSON upload of at most 8 MiB")
            rows = json.loads(replay_upload.getvalue())
            if not isinstance(rows, list) or len(rows) > 20_000:
                raise ValueError("Require a JSON array of at most 20,000 rows")
            report = compare(rows, cutoff=replay_cutoff, as_of=replay_as_of)
            st.json(report)
            if not report["baseline_matched"]["settled"]:
                st.info("No qualifying settled picks. This is not an ROI result.")
        except (ValueError, TypeError, AttributeError, RecursionError, OverflowError):
            st.error("Replay blocked. Check the JSON array and the two timezone-aware timestamps.")


def secret_or_env(name: str) -> str:
    try:
        value = st.secrets.get(name, "")
    except Exception:
        value = ""
    return str(value or os.getenv(name, "") or "")


def explain_error(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status in (401, 403):
        return "API key rejected"
    if status == 422:
        return "sport, market, or region not available"
    if status == 429:
        return "API quota or rate limit reached"
    return str(exc) or "request failed"


@st.cache_data(ttl=900, show_spinner=False)
def cached_sports(api_key: str):
    return list_sports(api_key, include_all=False)


api_key = st.sidebar.text_input("The Odds API key", value="", type="password") or secret_or_env("THE_ODDS_API_KEY")
regions = st.sidebar.multiselect("Regions", ["us", "us2", "uk", "eu", "au"], default=["us", "us2", "uk", "eu"])
max_events = st.sidebar.number_input("Max events", min_value=1, max_value=100, value=50)
snapshot_path = st.sidebar.text_input("Snapshot CSV path", "data/market_snapshots.csv")
latest_path = st.sidebar.text_input("Latest movement CSV path", "data/latest_market_movement.csv")
movers_path = st.sidebar.text_input("Top movers CSV path", "data/top_market_movers.csv")

if not api_key:
    st.warning("Enter The Odds API key or set THE_ODDS_API_KEY.")
    st.stop()

try:
    sports = cached_sports(api_key)
except Exception as exc:
    st.error(f"Could not load sports: {explain_error(exc)}")
    st.stop()

sport_options = {f"{sport.title} | {sport.key}": sport.key for sport in sports if not sport.has_outrights}
if not sport_options:
    st.error("No active non-outright sports returned by The Odds API.")
    st.stop()

choice = st.selectbox("Sport feed", list(sport_options.keys()))
sport_key = sport_options[choice]

if st.button("Capture snapshot", type="primary"):
    if not regions:
        st.error("Choose at least one region.")
        st.stop()
    with st.spinner("Capturing market snapshot"):
        try:
            summaries = scan_market(api_key, sport_key=sport_key, regions=",".join(regions), max_events=int(max_events))
            captured_at = datetime.now(timezone.utc).isoformat()
            snapshot = summaries_to_snapshot_frame(summaries)
            paper_receipts = capture_nba_receipts(summaries, captured_at) if sport_key == "basketball_nba" else []
            combined = append_snapshot_csv(snapshot, Path(snapshot_path))
            latest = latest_snapshot_with_movement(combined)
            movers = top_market_movers(combined)
            latest_output = Path(latest_path)
            movers_output = Path(movers_path)
            latest_output.parent.mkdir(parents=True, exist_ok=True)
            movers_output.parent.mkdir(parents=True, exist_ok=True)
            latest.to_csv(latest_output, index=False)
            movers.to_csv(movers_output, index=False)
        except Exception as exc:
            st.error(f"Capture failed: {explain_error(exc)}")
            st.stop()

    st.success(f"Captured {len(snapshot)} rows for {sport_key}.")
    if paper_receipts:
        st.download_button(
            "Download NBA pregame quote receipts (paper research)",
            json.dumps(paper_receipts, ensure_ascii=False, allow_nan=False),
            file_name="nba-pregame-quote-receipts.json", mime="application/json",
        )
    col1, col2, col3 = st.columns(3)
    col1.metric("Snapshot rows", len(snapshot))
    col2.metric("Total stored rows", len(combined))
    col3.metric("Top movers", len(movers))

    st.write("Top market movers")
    st.dataframe(movers, use_container_width=True, hide_index=True)
    st.download_button("Download top movers CSV", movers.to_csv(index=False), file_name="top_market_movers.csv", mime="text/csv")

    st.write("Latest line movement")
    st.dataframe(latest, use_container_width=True, hide_index=True)
    st.download_button("Download latest movement CSV", latest.to_csv(index=False), file_name="latest_market_movement.csv", mime="text/csv")

    with st.expander("Raw snapshot rows"):
        st.dataframe(snapshot, use_container_width=True, hide_index=True)
        st.download_button("Download this snapshot CSV", snapshot.to_csv(index=False), file_name="market_snapshot.csv", mime="text/csv")
else:
    st.info("Choose a sport and press Capture snapshot. Run it repeatedly over time to build opening, current, and closing movement.")
