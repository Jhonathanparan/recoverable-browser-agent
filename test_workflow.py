import unittest

from workflow import judge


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


if __name__ == "__main__":
    unittest.main()
