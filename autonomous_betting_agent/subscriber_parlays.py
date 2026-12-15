"""Subscriber ticket reviews. Never read joint-model approvals from an upload."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hmac
import math
import secrets

from .market_quote import MAX_AGE, utc_time
from .subscriber_exposure import event_token
from . import market_optimizer_preview as optimizer

# Only a ticket assessed here can survive the export gate. A restart or a move
# between workers requires another review, even if an uploaded digest matches.
_KEY = secrets.token_bytes(32)


def _seal(row):
    from .subscriber_intelligence import _canonical
    payload = {k: v for k, v in row.items() if k not in {
        "ticket_seal", "recommendation_id", "best_sportsbook", "best_decimal_odds",
    }}
    return hmac.digest(_KEY, _canonical(payload).encode(), "sha256").hex()


def validate_ticket(profile, row):
    from .subscriber_intelligence import stable_hash
    if (profile.get("parlay_preference") not in {"both", "parlay"}
            or row.get("ticket_profile") != stable_hash("recipient", profile)
            or not str(row.get("ticket_seal", "")).isascii()
            or not hmac.compare_digest(_seal(row), str(row.get("ticket_seal", "")))):
        return "ticket requires a new review"
    expiry = utc_time(row.get("expires_at_utc"))
    if not expiry or datetime.now(timezone.utc) >= expiry:
        return "expired ticket"
    return ""


def reviews(profile, markets, *, tickets=(), joints=()):
    """Compare within one accessible book. Bound work per profile and report.

    tickets and joints are server-side inputs only. Without both, this generates
    a zero-stake research comparison and never turns singles into a ticket.
    """
    from .parlay_engine import latest_joints, search_parlays
    from .subscriber_intelligence import _filter_reason, _personalize_row, stable_hash

    tickets, joints = tuple(tickets), tuple(joints)
    models = latest_joints(joints)
    books = defaultdict(list)
    for row in markets:
        if (row["final_action"] == optimizer.PLAYABLE_VALUE
                and _filter_reason(profile, row, leg=True) == "eligible"):
            books[row["sportsbook"].casefold()].append(row)
    found = []
    now = datetime.now(timezone.utc)
    for book in sorted(books)[:8]:
        pool = books[book]
        if len(pool) < 2:
            continue
        options = search_parlays(pool, sizes=(2, 3, 4, 5), now=now, tickets=tickets, joints=joints,
                                 budget=min(256, len(pool) * 8), limit=1)
        for result in options:
            if result["status"] == "NO BET" or not result.get("confidence") or not result.get("price"):
                continue
            legs = result["items"]
            # Keep original contract evidence private. Export only the public
            # line, event, price and model estimate for each reviewed leg.
            events = [leg["event_id"] for leg in legs]
            starts = [utc_time(leg["event_start_utc"]) for leg in legs]
            expiry = min(utc_time(leg["expires_at_utc"]) for leg in legs)
            observed = min(utc_time(leg["price_timestamp"]) for leg in legs)
            price, p = result["price"], result["confidence"]
            playable = result["status"] == "PLAYABLE"
            if not result["estimated_price"]:
                observed = utc_time(result["price_timestamp"])
                expiry = min(expiry, utc_time(result["expires_at_utc"]))
            if result["probability_lower"] is not None:
                # Even an unpriced comparison must retire with the evidence
                # behind its lower bound. Never extend it to a newer leg.
                modeled = utc_time(models[result["ticket_id"]]["modeled_at_utc"])
                expiry = min(expiry, modeled + MAX_AGE)
            if not observed <= now < expiry:
                continue
            # A ticket cannot receive a lower risk classification than its legs.
            # Require explicit high risk tolerance, and cap exposure at the
            # smallest permitted single-leg amount.
            approved = playable and profile["risk_level"] == "aggressive"
            reason = "eligible" if approved else ("risk level not allowed" if playable else "unverified combination")
            quote = _personalize_row(profile, legs[0])
            from .subscriber_report import ticket_leg_label
            descriptions = {
                es: [ticket_leg_label(leg, effect, es)
                     for leg, effect in zip(legs, result["contributions"], strict=True)]
                for es in (False, True)
            }
            quote.update(
                market_type="parlay", event_id="ticket:" + ":".join(sorted(event_token(e) for e in events)), leg_event_ids=events,
                event=" + ".join(leg["event"] for leg in legs), selection=" | ".join(descriptions[False]),
                selection_es=" | ".join(descriptions[True]),
                sport=" / ".join(sorted({leg["sport"] for leg in legs})),
                league=" / ".join(sorted({leg["league"] for leg in legs if leg["league"]})),
                line=None, team="", player="", prop_name="", event_start_utc=min(starts).isoformat(),
                price_timestamp=observed.isoformat(), expires_at_utc=expiry.isoformat(),
                decimal_odds=price, model_probability=p, calibrated_probability=p, confidence=p,
                minimum_playable_odds=math.nextafter(result["robust_break_even_price"] or 1 / p, math.inf), implied_probability=1 / price, ev=result["estimated_ev"],
                edge=p - 1 / price, risk_label=optimizer.HIGH, risk_score=3,
                source_action="BET" if playable else "WATCH", personal_action="BET" if approved else "WATCH",
                recommended_stake=min(_personalize_row({**profile, "parlay_preference": "single"}, leg)
                                      ["recommended_stake"] for leg in legs) if approved else 0.0,
                filter_reason=reason, why="verified ticket" if approved else "", why_not="" if approved else reason,
                ticket_profile=stable_hash("recipient", profile), estimated_price=result["estimated_price"],
                verification_method="ticket" if playable else "research",
                ticket_dependence=result["correlation_rating"],
                ticket_probability_lower=result["probability_lower"],
                ticket_price_source=result.get("source_mode", "estimate"),
                weakest_leg=result.get("weakest_leg"), weakest_basis=result["weakest_basis"], conservative_ev=result["uncertainty_adjusted_ev"],
            )
            weakest = quote["weakest_leg"]
            if isinstance(weakest, int) and 0 <= weakest < len(result["contributions"]):
                effect = result["contributions"][weakest]
                quote.update(without_ev=effect["without_ev"], ticket_without_price=effect["without_price"],
                             ticket_without_probability=effect["without_probability"],
                             ticket_without_estimated=effect["without_price_estimated"])
            if approved:
                # The conservative quarter-Kelly cap can only reduce the profile allocation.
                cap = profile["bankroll"] * quote["conservative_ev"] / (4 * (price - 1))
                quote["recommended_stake"] = min(quote["recommended_stake"], cap)
            quote["ticket_seal"] = _seal(quote)
            found.append(quote)
    return sorted(found, key=lambda r: (r["personal_action"] == "BET", r["ev"]), reverse=True)[:1]
