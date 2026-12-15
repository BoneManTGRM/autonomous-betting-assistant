"""Exercise the verification decision through Studio, its exports and the magazine."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from autonomous_betting_agent import magazine_second_page_patch as page2
from autonomous_betting_agent import report_verification_gate as gate
from autonomous_betting_agent.magazine_sale_ready_patch import _force_truthful_gate
from autonomous_betting_agent.report_display_contract import display_decision
from autonomous_betting_agent.report_product_layer import MagazineBrand
from autonomous_betting_agent.report_public_quality import public_action_label
from autonomous_betting_agent.report_studio_service import (
    ReportStudioFilters, build_report_studio_state, report_book_fingerprint,
)


def receipt(now, **changes):
    return {
        "event": "North vs South", "sport": "MLB", "provider_event_id": "game-1",
        "market_type": "moneyline", "selection": "North", "decimal_price": 2.0,
        "model_probability": 0.60, "model_market_edge": 0.10, "expected_value_per_unit": 0.2,
        "provider": "The Odds API", "odds_source": "The Odds API", "provider_verified": True,
        "book": "Fixture Book", "proof_id": "proof-1", "price_timestamp": now.isoformat(),
        "event_start_utc": (now + timedelta(hours=1)).isoformat(), **changes,
    }


@pytest.mark.parametrize("changes", [
    {"book": ""}, {"sportsbook": "Different Book"}, {"provider_verified": False},
    {"provider_verified": ""}, {"current_provider_verified": False}, {"odds_verified": False},
    {"provider_match_status": "not_matched"}, {"verified_price": 1.55},
    {"decimal_price": "2,0"}, {"decimal_price": -110}, {"price_timestamp": "now"},
    {"price_timestamp": "", "timestamp": "now"}, {"price_timestamp": "2026-01-01T12:00:00"},
    {"event_start_utc": ""}, {"event_start_utc": "2026-01-01T12:00:00Z"},
    {"price_stale": True}, {"event_started": True},
    {"event_status": "IN_PROGRESS"}, {"is_live": True, "live_clock": "10", "live_score": "0-0"},
    {"result_status": "WIN"}, {"grade": "lost"}, {"demo": True}, {"is_synthetic": True},
    {"model_probability_source": "market_baseline_only"}, {"sports_analysis_supported": False},
    {"consumer_action": "RESEARCH ONLY"}, {"provider_selection": "South"}, {"verified_market": "spread"},
    {"agent_decision": "WATCH ONLY"}, {"ledger_type": "research"}, {"publish_ready": False},
    {"market_type": "spread", "selection": "North-1.5", "provider_line": 1.5},
    {"market_type": "moneyline", "line": 2.5}, {"market_type": "spread", "line": "TBD"},
    {"selection": "Home", "selected_pick": "Away"},
    {"market_type": "total", "selection": "Over 3.5", "selected_pick": "North Over 3.5"},
    {"market_type": "team_total", "team": "North", "selection": "Over 3.5", "selected_pick": "South Over 3.5"},
])
def test_incomplete_conflicting_and_restricted_rows_cannot_be_repainted(changes):
    row = receipt(datetime.now(timezone.utc), **changes)
    before = deepcopy(row)
    assert not display_decision(row)["report_display_actionable"]
    assert not display_decision(_force_truthful_gate(row))["report_display_actionable"]
    assert public_action_label(row) != "VERIFIED CANDIDATE"
    assert not gate.should_render_verified_buyer_pick(dict(row, report_verification_class=gate.VERIFIED_BUYER_PICK))
    assert row == before


def test_receipt_age_expiry_and_start_boundaries_are_exclusive():
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    row = receipt(now)
    assert gate.verify_current_provider_match(row, now=now)["verified"]
    for changed in [
        {"price_timestamp": (now - timedelta(minutes=15)).isoformat()},
        {"price_timestamp": (now + timedelta(seconds=1)).isoformat()},
        {"verified_timestamp": (now - timedelta(seconds=1)).isoformat()},
        {"expires_at_utc": now.isoformat()}, {"event_start_utc": now.isoformat()},
        {"commence_time": (now + timedelta(hours=2)).isoformat()},
    ]:
        assert not gate.verify_current_provider_match(dict(row, **changed), now=now)["verified"]


def test_positive_stored_metrics_cannot_override_model_price_math_or_order():
    now = datetime.now(timezone.utc)
    for prob in ("0.6%", .4, .5):
        declined = gate.classify_report_row(receipt(now, calibrated_probability=prob), now)
        assert declined["report_verification_class"] == gate.NO_PRICE_REJECTED
        assert declined["expected_value_per_unit"] <= 0
    first = receipt(now, expected_value_per_unit=100, calibrated_probability="55%")
    second = receipt(now, provider_event_id="game-2", expected_value_per_unit=.01)
    picks = gate.build_verified_100_report_rows([first, second], now=now)
    assert [p["expected_value_per_unit"] for p in picks] == [.2, .1]
    assert [p["model_market_edge"] for p in picks] == [.1, .05]
    assert "Rows reviewed: 2. Verified buyer picks: 2. Excluded: 0." in picks[0]["report_shortfall_summary"]


def test_earlier_stale_receipt_does_not_consume_the_verified_slot():
    now = datetime.now(timezone.utc)
    stale, current = receipt(now - timedelta(minutes=20)), receipt(now)
    picks = gate.build_verified_100_report_rows([stale, current], now=now)
    assert picks[0]["report_verification_class"] == gate.VERIFIED_BUYER_PICK
    assert picks[0]["report_count_summary"]["rows_excluded_by_stale_timestamp"] == 1
    assert "Rows reviewed: 2. Verified buyer picks: 1. Excluded: 1." in picks[0]["report_shortfall_summary"]


@pytest.mark.parametrize("lang", ["en", "es"])
def test_studio_cards_exports_and_magazine_share_one_publication_decision(lang):
    now = datetime.now(timezone.utc)
    rows = [
        receipt(now, calibrated_probability=.55, raw_EV=30, raw_edge=.85, best_available_odds=8.5),
        receipt(now, event="Blue vs Gold", provider_event_id="game-2", proof_id="proof-2", ledger_type="research"),
        receipt(now, event="Red vs Black", provider_event_id="game-3", proof_id="proof-3", odds_verified=False),
    ]
    original = deepcopy(rows)
    state = build_report_studio_state(rows, MagazineBrand(language=lang),
        filters=ReportStudioFilters(language=lang, include_sports_context=False), source_note="session:test")
    assert rows == original
    assert state.groups["best_plays"]["event"].tolist() == ["North vs South"]
    assert state.diagnostics.official_publish_ready == 1
    assert state.exports.verification_manifest["live_api_claims"] == 1
    official = state.exports.whatsapp.split("Seguimiento de precio" if lang == "es" else "Price Watch")[0]
    assert "North vs South" in official and "Blue vs Gold" not in official and "Red vs Black" not in official
    assert "+5.0%" in official and "+10.0%" not in official
    assert ("SELECCIÓN VERIFICADA" if lang == "es" else "VERIFIED CANDIDATE") in official
    exported = {r["event"]: r for r in json.loads(state.exports.json_text)}
    for card in state.cards.to_dict("records"):
        row = exported[card["event"]]
        allowed = card["event"] == "North vs South"
        assert row["report_verification_class"] == card["report_verification_class"]
        assert bool(row["official_publish_ready"]) == allowed
        assert display_decision(_force_truthful_gate(card))["report_display_actionable"] == allowed
        assert page2._leg_is_eligible(page2._anchor_market(card))[0] == allowed
        if allowed:
            assert row["expected_value_per_unit"] == row["two_page_raw_EV"] == .1
            assert row["two_page_raw_edge"] == .05
            assert state.exports.page1_decision["decimal_odds"] == 2.0
            assert state.exports.page1_decision["EV"] == .1
            assert page2._anchor_market(card).ev == .1
        else:
            assert page2._final_status(card, lang)[0] == ("SIN SELECCIÓN VERIFICADA" if lang == "es" else "NO VERIFIED SELECTION")


def test_studio_book_cache_follows_input_workspace_and_expiration():
    now = datetime.now(timezone.utc)
    row = receipt(now)
    card = gate.classify_report_row(row, now)
    def key(data, workspace="one", source="session", background=b"bg"):
        return report_book_fingerprint([data], workspace=workspace, source=source, background=background)
    assert key(card) == key(gate.classify_report_row(row, now + timedelta(seconds=5)))
    assert key(card) != key(gate.classify_report_row(row, now + timedelta(minutes=15)))
    assert key(card) != key(card, workspace="two")
    assert key(card) != key(card, source="uploaded")
    assert key(card) != key(card, background=b"different")
    assert key(card) != key(dict(card, report_title="Updated title"))
    assert key(card) != key(dict(card, decimal_price=1.8))



def test_duplicate_and_correlated_quotes_lose_all_publication_flags():
    now = datetime.now(timezone.utc)
    row = receipt(now, publish_ready=True, official_publish_ready=True, report_lane="best_play")
    other_book = dict(row, book="Second Book", decimal_price=1.95)
    audit = gate.build_audit_rows([row, row, other_book], now=now)
    assert sum(bool(r["automated_live_provider_verified"]) for r in audit) == 1
    for excluded in audit[1:]:
        assert not excluded["publish_ready"]
        assert not excluded["official_publish_ready"]
        assert excluded["consumer_action"] == "AUDIT ONLY"
        assert excluded["report_verification_class"] == excluded["report_classification"] == gate.AUDIT_ONLY
        assert excluded["report_lane"] == "no_play"


def test_magazine_combination_notes_cannot_override_a_denial_or_an_expired_quote():
    from autonomous_betting_agent import chain_notes

    now = datetime.now(timezone.utc)
    row = receipt(now, chain_notes="STALE RECOMMENDATION", expected_value=9.5)
    assert chain_notes.classify(row) == chain_notes.ANCHOR
    assert chain_notes.chain_score(row)["ev"] == pytest.approx(.2)
    for veto in ({"agent_decision": "WATCH ONLY"}, {"provider_verified": False},
                 {"price_timestamp": (now - timedelta(hours=1)).isoformat()},
                 {"graded_result": "win"}, {"market_type": "spread"},
                 {"correlation_warning": "same game"}, {"risk": "RESEARCH ONLY"}):
        denied = dict(row, **veto)
        assert chain_notes.classify(denied) not in {chain_notes.ANCHOR, chain_notes.SMALL_COMBO}
        for lang in ("en", "es"):
            assert "STALE RECOMMENDATION" not in " ".join(chain_notes.notes(denied, lang))
    assert chain_notes.normalize_probability("0.5%") == .005
    assert chain_notes.normalize_edge("0,4%") == .004


@pytest.mark.parametrize("supplied, expected, shown", [
    ("1%", .01, "1%"), ("0.3%", .003, "0.3%"), ("52%", .52, "52%"), (.01, .01, "1%"),
])
def test_report_studio_respects_explicit_percent_units_across_exports(supplied, expected, shown):
    from autonomous_betting_agent.magazine_book_export import _why

    row = receipt(datetime.now(timezone.utc), model_probability=supplied, confidence="HIGH")
    state = build_report_studio_state([row], MagazineBrand(), source_note="uploaded:example.csv")
    card = state.cards.iloc[0].to_dict()
    assert card["model_probability"] == expected
    assert card["expected_value_per_unit"] == pytest.approx(2 * expected - 1)
    assert json.loads(state.exports.json_text)[0]["model_probability"] == expected
    assert not card["official_publish_ready"]
    for lang in ("en", "es"):
        for snapshot in (row, card):
            assert f": {shown} " in _why(snapshot, lang)[0]


def test_report_forecast_precedence_does_not_replace_low_probability_with_legacy_adjustment():
    from autonomous_betting_agent.magazine_book_export import _why
    from autonomous_betting_agent.report_product_layer import model_probability

    row = dict(model_probability="1%", learned_model_probability=.98, model_probability_clean=.86)
    assert model_probability(row) == (.01, "model_probability")
    assert "1%" in _why(row, "en")[0]
    row["calibrated_probability"] = "2%"
    assert model_probability(row) == (.02, "calibrated_probability")
    assert "2%" in _why(row, "en")[0]


@pytest.mark.parametrize("change", [
    {"model_probability": "1%", "model_prob": .98},
    {"model_probability": "bad", "learned_model_probability": .98},
    {"model_probability": "bad", "calibrated_probability": .98},
    {"calibrated_probability": "1%", "calibrated_prob": .98},
])
def test_invalid_forecast_cannot_reappear_on_second_report_pass(change):
    from autonomous_betting_agent.magazine_book_export import _why
    from autonomous_betting_agent.report_product_layer import model_probability

    row = receipt(datetime.now(timezone.utc), **change)
    state = build_report_studio_state([row], MagazineBrand(), source_note="session:test")
    for card in (state.cards.iloc[0].to_dict(), json.loads(state.exports.json_text)[0]):
        assert card['model_probability'] in (None, '')
        assert card['expected_value_per_unit'] in (None, '')
        assert model_probability(card)[0] is None
        assert not card['official_publish_ready']
        assert "not supplied" in _why(card, "en")[0]


@pytest.mark.parametrize("raw, permitted", [(.60, True), (.01, False)])
def test_original_forecast_is_preserved_for_calibrated_price_check(raw, permitted):
    row = receipt(datetime.now(timezone.utc), model_probability=raw, model_prob=f"{raw:.0%}",
                  calibrated_probability="55%")
    state = build_report_studio_state([row], MagazineBrand(), source_note="session:test")
    for card in (state.cards.iloc[0].to_dict(), json.loads(state.exports.json_text)[0]):
        assert card["original_model_probability"] == raw
        assert gate.verify_current_provider_match(card)["raw_model_probability"] == raw
        assert card["model_probability"] == card["model_prob"] == .55
        assert bool(card["official_publish_ready"]) is permitted
        assert (card["report_verification_class"] == gate.VERIFIED_BUYER_PICK) is permitted


@pytest.mark.parametrize("odds_flag", [False, True, None])
def test_completed_archive_price_is_visible_but_never_verified_in_studio(odds_flag):
    row = {
        "sport": "Soccer", "league": "Premier League", "event": "Liverpool vs Bournemouth",
        "event_id": "E0-2025-08-15-LIV-BOU", "event_start_utc": "2025-08-15T19:00:00Z",
        "selection": "Liverpool", "market_type": "moneyline", "decimal_odds": 1.30,
        "sportsbook": "Bet365", "odds_source": "Football-Data.co.uk",
        "source_mode": "historical", "event_status": "finished", "odds_verified": odds_flag,
    }
    state = build_report_studio_state([row], MagazineBrand(),
        filters=ReportStudioFilters(include_sports_context=False), source_note="uploaded:archive.csv")
    for card in (state.cards.iloc[0], json.loads(state.exports.json_text)[0]):
        assert card["decimal_price"] == 1.3
        assert not card["odds_verified"]
        assert not card["official_publish_ready"]
    assert state.exports.verification_manifest["live_api_claims"] == 0


@pytest.mark.parametrize("change", [
    {"odds_verified": False}, {"provider_verified": False}, {"price_timestamp": ""},
    {"book": "consensus_average"}, {"quote_status": "withdrawn"},
    {"source_mode": "archive"}, {"odds_source": "historical odds"}, {"data_source": "offline"},
])
def test_source_label_and_price_cannot_restore_missing_or_refused_verification(change):
    from autonomous_betting_agent.report_product_layer import enrich_rows

    row = receipt(datetime.now(timezone.utc), **change)
    card = enrich_rows([row]).iloc[0]
    assert not card["odds_verified"]
    assert not card["publish_ready"]
    assert not gate.classify_report_row(row)["odds_verified"]


def test_current_price_and_profitable_forecast_are_distinct_checks_on_reexport():
    now = datetime.now(timezone.utc)
    priced = gate.classify_report_row(receipt(now, model_probability=.40), now)
    assert priced["odds_verified"]
    assert priced["report_verification_class"] == gate.NO_PRICE_REJECTED
    expired = gate.classify_report_row(priced, now + timedelta(minutes=15))
    assert not expired["odds_verified"]
