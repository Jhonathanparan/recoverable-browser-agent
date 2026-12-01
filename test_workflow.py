import unittest

from review import judge, review_evidence_id, review_route


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "plan": {"invoice": "INV-104"},
            "amounts": {"total_cents": 6725},
            "policy": {"currency": "USD", "review_threshold_cents": 6000},
            "browser_evidence": {"invoice": "INV-104", "currency": "USD", "total_cents": 6725},
        }

    def test_matching_invoice_escalates_at_threshold(self):
        self.state["amounts"]["total_cents"] = 6000
        self.state["browser_evidence"]["total_cents"] = 6000
        self.assertEqual(judge(self.state)["packet"]["decision"], "manager_review_required")

    def test_matching_invoice_just_below_threshold_is_ready(self):
        self.state["amounts"]["total_cents"] = 5999
        self.state["browser_evidence"]["total_cents"] = 5999
        self.assertEqual(judge(self.state)["packet"]["decision"], "ready_for_operator")

    def test_amount_mismatch_stops_packet(self):
        self.state["browser_evidence"]["total_cents"] = 6724
        self.assertEqual(judge(self.state)["packet"]["decision"], "evidence_mismatch")

    def test_currency_mismatch_stops_packet(self):
        self.state["browser_evidence"]["currency"] = "CAD"
        self.assertEqual(judge(self.state)["packet"]["decision"], "evidence_mismatch")

    def test_manager_review_enabled_only_for_matching_high_value_invoice(self):
        self.state["require_review"] = True
        packet = judge(self.state)["packet"]
        self.assertEqual(packet["review"], {"status": "pending"})
        self.assertEqual(review_route({"packet": packet}), "manager_review")

        self.state["browser_evidence"]["invoice"] = "INV-103"
        packet = judge(self.state)["packet"]
        self.assertFalse(packet["checks"]["invoice_matches"])
        self.assertNotIn("review", packet)
        self.assertEqual(review_route({"packet": packet}), "done")

    def test_evidence_id_covers_checks_and_amount_but_excludes_review_metadata(self):
        packet = judge(self.state)["packet"]
        fingerprint = packet["evidence_id"]
        approved = {**packet, "review": {"status": "approved", "reviewer": "Demo Manager"}}
        self.assertEqual(review_evidence_id(approved, fingerprint), fingerprint)

        modified = {**packet, "evidence": {**packet["evidence"], "total_cents": 6724}}
        with self.assertRaisesRegex(ValueError, "does not match its fingerprint"):
            review_evidence_id(modified)

    def test_mismatched_expected_id_fails(self):
        packet = judge(self.state)["packet"]
        with self.assertRaisesRegex(ValueError, "differs from the pending packet"):
            review_evidence_id(packet, "0" * 64)


if __name__ == "__main__":
    unittest.main()
