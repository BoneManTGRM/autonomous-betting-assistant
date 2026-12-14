from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd

from autonomous_betting_agent.report_product_layer import MagazineBrand
from autonomous_betting_agent.report_studio_service import ReportStudioFilters, build_report_studio_state, report_studio_summary


def sample_rows() -> pd.DataFrame:
    now = datetime.now(timezone.utc)
    return pd.DataFrame([
        {"event": "Upcoming Edge", "sport": "MLB", "market_type": "moneyline", "selection": "A",
         "model_probability": 0.62, "sports_analysis_supported": True, "learned_model_probability": 0.62, "decimal_price": 2.10, "odds_source": "The Odds API",
         "provider_event_id": "fixture-2", "provider_verified": True, "sportsbook": "Book A",
         "price_timestamp": now.isoformat(), "event_start_utc": (now + timedelta(hours=1)).isoformat(),
         "proof_id": "P2", "grade": "PENDING"},
        {"event": "Official Edge", "sport": "MLB", "prediction": "Moneyline: A", "learned_model_probability": 0.62, "decimal_price": 2.10, "odds_source": "The Odds API", "proof_id": "P1", "grade": "WIN"},
        {"event": "High Probability Research", "sport": "Boxing", "prediction": "Game total: Over 10.5", "learned_model_probability": 0.745, "decimal_price": 1.30, "odds_source": "The Odds API", "grade": "WIN"},
        {"event": "Negative Edge Loss", "sport": "Soccer", "prediction": "Game total: Under 2.5", "learned_model_probability": 0.70, "decimal_price": 1.40, "odds_source": "The Odds API", "grade": "LOSS"},
        {"event": "Missing Odds", "sport": "WNBA", "prediction": "Moneyline: B", "learned_model_probability": 0.66, "odds_source": "api limit", "grade": "PENDING"},
        {"event": "Unsupported Tennis", "sport": "tennis", "prediction": "Moneyline: C", "learned_model_probability": 0.72, "decimal_price": 2.00, "odds_source": "The Odds API", "grade": "WIN"},
    ])


def run_smoke_test() -> None:
    brand = MagazineBrand(brand_name="ABA Signal Pro", report_title="Studio Service Smoke Test", workspace_id="studio_service_test")
    state = build_report_studio_state(sample_rows(), brand, filters=ReportStudioFilters(max_rows=75, language="en", mode="consumer"), source_note="smoke")
    summary = report_studio_summary(state)
    assert summary["raw_rows"] == 6
    assert summary["cards"] == 6
    assert summary["official_publish_ready"] == 1
    # A learned display value alone cannot substitute for a frozen original.
    missing = sample_rows().drop(columns=["model_probability"])
    abstain = build_report_studio_state(missing, brand, filters=ReportStudioFilters(max_rows=75))
    assert report_studio_summary(abstain)["official_publish_ready"] == 0
    assert abstain.groups["best_plays"].empty
    assert summary["client_report_ready"] == 4
    assert summary["learning_ready"] == 3
    assert summary["data_issues"] == 2
    assert state.groups["best_plays"]["event"].tolist() == ["Upcoming Edge"]
    assert state.exports.pdf_bytes.startswith(b"%PDF")
    assert state.exports.html
    assert state.exports.whatsapp
    assert state.exports.feed["schema_version"] == "aba-report-feed-v2"
    assert "by_edge_bucket" in state.audit
    assert not state.audit["negative_edge_winners"].empty

    filtered = build_report_studio_state(sample_rows(), brand, filters=ReportStudioFilters(selected_sports=("MLB",), max_rows=75))
    filtered_summary = report_studio_summary(filtered)
    assert filtered_summary["cards"] == 2
    assert filtered_summary["official_publish_ready"] == 1


if __name__ == "__main__":
    run_smoke_test()
    print("report studio service smoke test passed")
