"""Local positive control shared by the report smoke checks. No external calls."""
from datetime import datetime, timedelta, timezone


def upcoming_receipt() -> dict:
    now = datetime.now(timezone.utc)
    return {
        "event": "Upcoming Edge", "sport": "MLB", "market_type": "moneyline", "selection": "A",
        "model_probability": 0.62, "sports_analysis_supported": True, "learned_model_probability": 0.62,
        "decimal_price": 2.10, "odds_source": "The Odds API", "provider_event_id": "fixture-upcoming",
        "provider_verified": True, "sportsbook": "Book A", "price_timestamp": now.isoformat(),
        "event_start_utc": (now + timedelta(hours=1)).isoformat(), "proof_id": "upcoming", "grade": "PENDING",
    }
