"""Normalization shares one key scan per operation and never caches user rows."""
from autonomous_betting_agent.row_normalizer import (
    first_value, has_void_label, normalize_row, normalized_mapping, result_status,
)


class CountingRow(dict):
    scans = 0

    def items(self):
        self.scans += 1
        return super().items()


def test_wide_row_scanned_once_and_mutations_visible_on_next_call():
    row = CountingRow({"Pick": "A", "Actual Winner": "a", "Status": "pending", "Price": 1.75})
    first = normalize_row(row)
    assert row.scans == 1
    assert first["result_status"] == "win"
    row.update({"Actual Winner": "B", "Price": 2})
    second = normalize_row(row)
    assert row.scans == 2
    assert second["result_status"] == "loss"
    assert (first["decimal_price"], second["decimal_price"]) == (1.75, 2.0)
    row["Result Note"] = "match postponed"
    assert result_status(row) == "void"
    assert row.scans == 3
    del row["Result Note"]
    assert result_status(row) == "loss"
    assert row.scans == 4


def test_last_key_collision_and_first_nonblank_alias_preserve_raw_value_types():
    row = {
        "model_probability": 0.12, " Model-Probability ": " 65% ", "confidence probability": 0.9,
        "Decimal Price": 2.25, "decimal-price": "N/A", "Best Price": "1.80", "Price": 3,
        "verified grade": "WIN", "result": "loss", "BOOKS": False, "bookmaker count": 3,
    }
    normalized = normalize_row(row)
    assert normalized["model_probability"] == 0.65
    assert normalized["decimal_price"] == 1.8
    assert normalized["books"] == "False"
    assert normalized["result_status"] == "win"
    assert first_value(row, (" Model Probability ",)) == " 65% "
    assert not has_void_label(row)
    # Adding a later spelling of the same key changes the winner, even if the first spelling exists.
    row["Verified-Grade"] = "push"
    assert has_void_label(row)
    assert normalize_row(row)["result_status"] == "void"
    snapshot = normalized_mapping(row)
    snapshot["verified_grade"] = "loss"
    assert result_status(row) == "void"
