#!/usr/bin/env python3
"""
Automated self-test suite for 3PL & Carrier Overcharge Auditor (v1.2).
Zero external dependencies (Python 3.9+ stdlib unittest).

Run:
    python test_3pl_auditor.py
"""

from __future__ import annotations

import csv
import pathlib
import tempfile
import unittest
from decimal import Decimal

from audit_3pl_invoices import audit_3pl, parse_money, parse_weight


class Test3PLCarrierAuditor(unittest.TestCase):
    def test_decimal_money_and_blank_none_guard(self) -> None:
        self.assertEqual(parse_money("14,00 €"), Decimal("14.00"))
        self.assertEqual(parse_money("1.250,50 €"), Decimal("1250.50"))
        self.assertEqual(parse_money("1.234"), Decimal("1234"))
        self.assertEqual(parse_money("14,50-"), Decimal("-14.50"))
        self.assertEqual(parse_money("(18.50)"), Decimal("-18.50"))
        self.assertIsNone(parse_money(""))
        self.assertIsNone(parse_weight(""))
        self.assertEqual(parse_weight("1.234"), Decimal("1.234"))

    def test_volumetric_divisor_sla_deadline_cap_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            ship = tdp / "ship.csv"
            # DPD divisor = 4000: 20*20*10/4000 = 1.0 kg volumetric vs 1.1 kg actual + 0.1 tare = 1.2 kg
            ship.write_text(
                "tracking_number;actual_weight_kg;tare_weight_kg;length_cm;width_cm;height_cm;contract_rate;is_remote_zone\n"
                "DHL-001;1,0;0,1;20;20;10;\"8,50 €\";no\n"
                "DPD-002;1,1;0,1;20;20;10;\"5,20 €\";no\n"
                "PNL-003;1,5;0,1;20;20;10;\"6,90 €\";yes\n",
                encoding="utf-8",
            )
            bill = tdp / "bill.csv"
            bill.write_text(
                "invoice_no;ship_date;tracking_number;carrier;billed_weight_kg;billed_net;extra_surcharge;delivery_status\n"
                "INV-1;2026-12-01;DHL-001;DHL;3,5;\"14,00 €\";\"4,50 €\";lost\n"
                "INV-1;2026-12-01;DPD-002;DPD;1,3;\"7,20 €\";\"3,00 €\";delivered\n"
                "INV-1;2026-12-01;DPD-002;DPD;1,3;\"7,20 €\";\"0,00 €\";delivered\n"
                "INV-1;2026-12-01;PNL-003;PostNL;1,5;\"6,90 €\";\"3,50 €\";delivered\n",
                encoding="utf-8",
            )
            state = tdp / "claims_state.json"
            out = tdp / "out"
            s = audit_3pl(ship, bill, "EUR", out, state_file=state)
            self.assertEqual(s["version"], "1.2")
            self.assertEqual(s["per_awb_cap_asserted"], True)
            # DHL-001 capped at 18.50 with 30-day deadline (2026-12-31)
            # DPD-002 volumetric > 1.2kg (2.00) + bogus remote (3.00) + duplicate row (7.20) = 12.20
            self.assertAlmostEqual(float(s["total_recoverable_claims"]), 30.70, places=2)
            with (out / "carrier_dispute_claim.csv").open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            dhl = [r for r in rows if r["tracking_number"] == "DHL-001"][0]
            self.assertEqual(dhl["claim_amount"], "18.50")
            self.assertEqual(dhl["claim_deadline"], "2026-12-31")
            self.assertEqual(dhl["currency"], "EUR")

            # Idempotent rerun skips all previously claimed rows
            out2 = tdp / "out2"
            s2 = audit_3pl(ship, bill, "EUR", out2, state_file=state)
            self.assertEqual(s2["disputes_flagged"], 0)
            self.assertGreaterEqual(int(s2["skipped_idempotent"]), 4)

    def test_line_level_charge_code_and_credit_note_netting(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            ship = tdp / "ship.csv"
            ship.write_text("tracking_number;actual_weight_kg;contract_rate;is_remote_zone\nDHL-9;1,0;6,00;no\n", encoding="utf-8")
            bill = tdp / "bill.csv"
            # Multi-line invoice: BASE + FUEL + REMOTE + offsetting credit note on REMOTE -> 0 claims!
            bill.write_text(
                "invoice_no;carrier;tracking_number;charge_code;amount_net\n"
                "INV-9;DHL;DHL-9;BASE;\"6,00 €\"\n"
                "INV-9;DHL;DHL-9;FUEL;\"0,80 €\"\n"
                "INV-9;DHL;DHL-9;REMOTE;\"4,50 €\"\n"
                "INV-9;DHL;DHL-9;REMOTE;\"4,50-\"\n",
                encoding="utf-8",
            )
            s = audit_3pl(ship, bill, "EUR", tdp / "out")
            self.assertEqual(s["disputes_flagged"], 0)
            self.assertAlmostEqual(float(s["total_billed"]), 6.80, places=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
