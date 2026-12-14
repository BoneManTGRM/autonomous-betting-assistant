"""Session handoff must preserve identities and rebuild the whole ledger or nothing."""
import hashlib
import json
from copy import deepcopy

import pytest

from autonomous_betting_agent import subscriber_backup as backup
from autonomous_betting_agent import subscriber_intelligence as signals
from autonomous_betting_agent import subscriber_ledger as ledger


def _profiles():
    return [
        signals.normalize_profile(dict(subscriber_id="a", name="José, M.", bankroll=250,
            sportsbooks="Caliente;Playdoit", max_daily_bets=0, max_stake_per_bet=0, avoid_list="A;B")),
        signals.normalize_profile(dict(subscriber_id="b", enabled=False, bankroll=0)),
    ]


def _report():
    return ledger.build_subscriber_ledger_reports("alpha", [
        dict(subscriber_id="a", ledger_id="one", event_id="E1", result="win", stake=2,
             odds=2.75, fees_units=0.25, date="2026-06-02", selection="A", line=-1.5),
        dict(subscriber_id="a", ledger_id="two", event_id="E2", result="pending", stake=15),
        dict(subscriber_id="former", ledger_id="one", event_id="E1", result="unknown"),
    ])


def _rehash(payload):
    """An editor can recompute the checksum, so validate the contents independently."""
    payload.pop("sha256", None)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    payload["sha256"] = hashlib.sha256(canonical).hexdigest()
    return json.dumps(payload).encode()


def test_backup_roundtrip_preserves_profiles_and_actual_receipts_only():
    profiles, report = _profiles(), _report()
    before = deepcopy((profiles, report))
    data = backup.create_backup("alpha", profiles, report)
    assert set(json.loads(data)) == {"schema_version", "workspace_id", "profiles", "ledger_rows", "sha256"}
    saved, rebuilt = backup.read_backup("alpha", data)
    assert saved == profiles and saved is not profiles
    assert rebuilt["ledger_hash"] == report["ledger_hash"]
    assert rebuilt["ledger_status"] == ledger.REVIEW
    assert rebuilt["global_summary"]["profit_loss"] == 3.25
    assert rebuilt["global_summary"]["pending"] == 1
    assert rebuilt["ledger_rows"][0]["profit_basis"] == "derived_after_explicit_fees"
    assert backup.create_backup("alpha", saved, rebuilt) == data
    assert before == (profiles, report)


def test_profiles_or_ledger_alone_are_supported():
    profiles, report = _profiles(), _report()
    data = backup.create_backup("alpha", profiles, None)
    assert backup.read_backup("alpha", b"\xef\xbb\xbf" + data) == (profiles, None)
    saved, rebuilt = backup.read_backup("alpha", backup.create_backup("alpha", [], report))
    assert saved == [] and rebuilt["ledger_hash"] == report["ledger_hash"]
    with pytest.raises(ValueError):
        backup.create_backup("alpha", [], None)


def test_checksum_and_workspace_reject_accidents():
    data = backup.create_backup("alpha", _profiles(), _report())
    with pytest.raises(ValueError):
        backup.read_backup("beta", data)
    with pytest.raises(ValueError):
        backup.read_backup("alpha", data.replace(b'"enabled":false', b'"enabled":true'))
    with pytest.raises(ValueError):
        backup.create_backup("beta", _profiles(), _report())
    with pytest.raises(ValueError):
        backup.create_backup("../alpha", _profiles(), None)


@pytest.mark.parametrize("edit", [
    lambda p: p.update(schema_version="unknown"),
    lambda p: p.update(session_key="private"),
    lambda p: p["profiles"][0].update(enabled=1),
    lambda p: p["profiles"][0].update(preferred_sports=[{"label": "invalid"}]),
    lambda p: p["profiles"][0].update(max_daily_bets=1),
    lambda p: p["profiles"][0].pop("enabled"),
    lambda p: p["profiles"].append(p["profiles"][0]),
    lambda p: p["ledger_rows"][0].update(workspace_id="beta"),
    lambda p: p["ledger_rows"][0].update(accounting_quarantined=0),
    lambda p: p["ledger_rows"][0].update(stake=200),
    lambda p: p["ledger_rows"][0].update(proof_hash="invalid"),
    lambda p: p["ledger_rows"].append(p["ledger_rows"][0]),
    lambda p: p.update(profiles={}),
    lambda p: p.update(ledger_rows=None),
])
def test_rehashed_invalid_records_block_the_whole_restore(edit):
    payload = json.loads(backup.create_backup("alpha", _profiles(), _report()))
    edit(payload)
    with pytest.raises(ValueError):
        backup.read_backup("alpha", _rehash(payload))


def test_bad_session_data_cannot_generate_an_unrestorable_copy():
    profiles = _profiles()
    profiles[0]["name"] = "Edited"
    with pytest.raises(ValueError):
        backup.create_backup("alpha", profiles, _report())
    report = _report()
    report["global_summary"]["profit_loss"] = 900
    with pytest.raises(ValueError):
        backup.create_backup("alpha", _profiles(), report)
    blocked = ledger.build_subscriber_ledger_reports("alpha", [
        {"subscriber_id": "a", "result": "pending"}, {"subscriber_id": "", "result": "win"}])
    with pytest.raises(ValueError):
        backup.create_backup("alpha", _profiles(), blocked)


def test_credential_like_text_cannot_travel_in_a_label():
    profile = signals.normalize_profile(dict(subscriber_id="a", enabled=False, name="password=fixture"))
    with pytest.raises(ValueError):
        backup.create_backup("alpha", [profile], None)
    report = ledger.build_subscriber_ledger_reports("alpha", [
        dict(subscriber_id="a", event_id="E", result="pending", event="token=fixture")])
    with pytest.raises(ValueError):
        backup.create_backup("alpha", [], report)


@pytest.mark.parametrize("data", [
    None, "", b"", b"\xff", b"[]", b'{"x":NaN}', b'{"x":1e999}', b'{"x":"\\ud800"}', b"[" * 5000,
])
def test_invalid_format_raises_value_error(data):
    with pytest.raises(ValueError):
        backup.read_backup("alpha", data)


def test_duplicate_nested_json_fields_rejected_even_with_matching_checksum():
    data = backup.create_backup("alpha", _profiles(), None)
    duplicate = data.replace(b'"enabled":false', b'"enabled":true,"enabled":false')
    with pytest.raises(ValueError, match="Duplicate"):
        backup.read_backup("alpha", duplicate)


def test_size_limit_is_the_same_in_both_directions(monkeypatch):
    data = backup.create_backup("alpha", _profiles(), None)
    monkeypatch.setattr(backup, "MAX_UPLOAD_BYTES", len(data) - 1)
    with pytest.raises(ValueError):
        backup.create_backup("alpha", _profiles(), None)
    with pytest.raises(ValueError):
        backup.read_backup("alpha", data)
