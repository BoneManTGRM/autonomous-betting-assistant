import copy
import unittest
from autonomous_betting_agent.nba_price_paper_replay import assess, compare

def receipt(e, stamp, price, day):
    return {"event_id": e, "home_team":"H", "away_team":"A", "sport_key":"basketball_nba",
            "market":"h2h", "event_start_utc":f"2026-12-{day}T19:00:00Z",
            "selections":[{"selection":"H","line":None},{"selection":"A","line":None}],
            "books":[dict(book_key=k, price_timestamp=stamp, decimal_odds=p) for k,p in
                     [("offered",[price,1.85]),("b",[1.90,1.90]),("c",[1.90,1.90]),("d",[1.90,1.90])]]}

def row(e, price, winner, day):
    return {"entry_receipt":receipt(e,f"2026-12-{day}T18:55:00Z",price,day),
            "close_receipt":receipt(e,f"2026-12-{day}T18:59:00Z",2.20,day),
            "pick_at":f"2026-12-{day}T18:56:00Z","entry_observed_at":f"2026-12-{day}T18:55:30Z",
            "close_observed_at":f"2026-12-{day}T18:59:30Z","settled_at":f"2026-12-{day}T22:00:00Z",
            "selection":"H","offered_book":"offered","entry_odds":price,"winner":winner}

def replay(rows):
    return compare(rows,cutoff="2026-12-10T00:00:00Z",as_of="2026-12-16T00:00:00Z")

class PaperTest(unittest.TestCase):
    def test_same_tape_baseline_and_gate(self):
        r=replay([row("a",2.3,"H",11),row("b",1.9,"A",12)])
        self.assertEqual(r["baseline_matched"]["settled"],2)
        self.assertEqual(r["price_filter"]["settled"],1)
        self.assertAlmostEqual(r["baseline_matched"]["net_units"],.29)
        self.assertAlmostEqual(r["price_filter"]["net_units"],1.295)
        self.assertAlmostEqual(r["price_filter"]["mean_closing_value"],.15)
    def test_future_quote_rejected(self):
        a=row("a",2.3,"H",11)
        a["entry_receipt"]["books"][0]["price_timestamp"]="2026-12-11T18:55:45Z"
        r=replay([a]); self.assertEqual(r["baseline_matched"]["settled"],0)
    def test_wrong_close_no_credit(self):
        a=row("a",2.3,"H",11); a["close_receipt"]["event_id"]="other"
        r=replay([a]);self.assertEqual(r["price_filter"]["closing_value_samples"],0)
        self.assertEqual(r["price_filter"]["settled"],1)
    def test_duplicate_matchup_not_counted(self):
        a=row("a",2.3,"H",11)
        r=replay([a,copy.deepcopy(a)])
        self.assertEqual(r["dispositions"]["duplicate_event"],2)
        self.assertEqual(r["baseline_matched"]["settled"],0)
    def test_target_not_its_own_reference(self):
        a=row("a",2.3,"A",11); a["entry_receipt"]["books"].pop()
        r=replay([a]);self.assertEqual(r["dispositions"]["insufficient_reference_books"],1)
        self.assertEqual(r["price_filter"]["settled"],0)
    def test_stale_quote_rejected(self):
        a=row("a",2.3,"H",11); a["entry_receipt"]["books"][0]["price_timestamp"]="2026-12-11T18:40:00Z"
        self.assertEqual(replay([a])["baseline_matched"]["settled"],0)
    def test_post_start_close_never_counts(self):
        a=row("a",2.3,"H",11);a["close_observed_at"]="2026-12-11T19:00:01Z"
        self.assertEqual(replay([a])["price_filter"]["closing_value_samples"],0)
    def test_spread_never_counts(self):
        a=row("a",2.3,"H",11);a["entry_receipt"]["market"]="spreads"
        self.assertEqual(replay([a])["baseline_matched"]["settled"],0)

    def test_receipt_export_is_nba_pregame_and_dedups_sides(self):
        import json
        from types import SimpleNamespace as NS
        from autonomous_betting_agent.nba_price_paper_replay import capture_nba_receipts
        raw = row("a", 2.30, "H", 11)["entry_receipt"]
        outcome = NS(market="h2h", baseline_components_json=json.dumps(raw))
        event = NS(sport_key="basketball_nba", event_id="a", home_team="H", away_team="A",
                   commence_time=raw["event_start_utc"], outcomes=[outcome, outcome])
        self.assertEqual(len(capture_nba_receipts([event], "2026-12-11T18:56:00Z")), 1)
        self.assertEqual(capture_nba_receipts([event], "2026-12-11T19:00:00Z"), [])
        event.event_id = "different"
        self.assertEqual(capture_nba_receipts([event], "2026-12-11T18:56:00Z"), [])
